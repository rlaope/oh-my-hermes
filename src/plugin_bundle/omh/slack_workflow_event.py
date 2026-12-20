"""Authenticate the shape of a Slack event already received by Hermes.

A regular message has its own ts, even in a thread. A slash command has
a trigger_id instead. Never treat a thread anchor as the invocation id.
The host owns Slack and the permissions. No raw event is stored here.
"""
from __future__ import annotations

from collections.abc import Mapping
import hashlib
import threading
import time

from .messenger_gate import _adapter

# A bounded duplicate filter for re-delivery while the gateway is running.
# The persistent worker also has a durable per-objective idempotency key.
_seen: dict[bytes, float] = {}
_lock = threading.Lock()
_REPLAY_SECONDS = 300
_MAX_EVENTS = 4096


def _identifier(value: object) -> bool:
    return (isinstance(value, str) and 0 < len(value) <= 512 and value.isascii()
            and value.isprintable() and " " not in value)


def _slash(event, raw: Mapping, command: str) -> bool:
    """Check both Slack's native slash form and Hermes' /hermes subcommand mapping."""
    if not _identifier(raw.get("trigger_id")) or getattr(event, "reply_to_message_id", None):
        return False
    # As in Hermes' slash_thread_id, prefer thread_ts to message_ts. Reject
    # contradictory anchors instead of choosing one of two different threads.
    parts = [raw, *(raw[k] for k in ("message", "container") if isinstance(raw.get(k), Mapping))]
    thread = getattr(event.source, "thread_id", None) or None
    for key in ("thread_ts", "message_ts"):
        anchors = [part[key] for part in parts if part.get(key)]
        if anchors:
            if not _identifier(thread) or any(value != thread for value in anchors):
                return False
            break
    else:
        if thread:
            return False
    args = raw["text"].strip()
    shown = event.text.strip()
    if raw["command"] == "/" + command:
        return shown == (raw["command"] + " " + raw["text"]).strip()
    if raw["command"] != "/hermes" or not args:
        return False
    head, *tail = args.split(maxsplit=1)
    if head.casefold() != command or (tail and args[len(head)] not in " \t"):
        return False
    # An unregistered DAG can reach the gateway as plain text. A background
    # operation always needs the registered, normalized /persistent command.
    mapped = "/" + command + (" " + tail[0] if tail else "")
    return shown == mapped or (command != "persistent" and shown == args)


def _message(event, raw: Mapping, gateway) -> bool:
    source = event.source
    ts = raw.get("ts")
    if (raw.get("type") not in ("message", "app_mention") or not _identifier(ts)
            or ts != getattr(event, "message_id", None)
            or (getattr(source, "message_id", None) and source.message_id != ts)
            or (raw.get("app_id") and not raw.get("client_msg_id"))):
        return False
    root = raw.get("thread_ts")
    thread = getattr(source, "thread_id", None) or None
    reply = getattr(event, "reply_to_message_id", None) or None
    if root and root != ts:
        # The Slack adapter places the thread root in reply_to_message_id.
        if not _identifier(root) or root != thread or root != reply:
            return False
    elif thread not in (None, ts) or reply:
        return False
    # Quoted rich text can be absent from the flat text used to detect a command.
    blocks = raw.get("blocks") or []
    if not isinstance(blocks, list):
        return False
    for block in blocks:
        if not isinstance(block, Mapping) or block.get("type") != "rich_text":
            return False
        sections = block.get("elements")
        if not isinstance(sections, list):
            return False
        for section in sections:
            if not isinstance(section, Mapping) or section.get("type") != "rich_text_section":
                return False
    original = raw["text"].strip()
    if original.startswith("<@"):
        adapter = _adapter(gateway, source)
        teams = getattr(adapter, "_team_bot_user_ids", None)
        bot = teams.get(source.scope_id) if isinstance(teams, Mapping) and teams else getattr(adapter, "_bot_user_id", None)
        if not _identifier(bot) or not original.startswith(f"<@{bot}>"):
            return False
        original = original[len(bot) + 3:].lstrip()
    # Slack blocks slash invocations in threads. Accept the host's exact
    # leading ! to / substitution only when it has actually been made.
    if original.startswith("!") and event.text.strip().startswith("/"):
        original = "/" + original[1:]
    return original == event.text.strip()


def direct(event, gateway, command: str) -> bool:
    source, raw = event.source, event.raw_message
    team = getattr(source, "scope_id", None)
    if (not isinstance(raw, Mapping) or not isinstance(raw.get("text"), str)
            or (command == "persistent" and len(raw["text"].strip().splitlines()) != 1)
            or not all(_identifier(v) for v in (team, source.user_id, source.chat_id))
            or not (raw.get("team_id") or raw.get("team"))
            or any(raw.get(k) and raw[k] != team for k in ("team_id", "team", "user_team"))
            or any(raw.get(k) for k in ("bot_id", "bot_profile", "is_bot", "subtype", "edited", "files",
                                         "attachments", "_slack_changed_event_ts", "_hermes_force_process",
                                         "_hermes_reaction", "is_share", "forwarded"))
            or getattr(source, "prospective_thread_id", None)):
        return False
    profile = raw.get("user_profile")
    if isinstance(profile, Mapping) and profile.get("is_bot"):
        return False
    slash = "command" in raw
    if (raw.get("user_id" if slash else "user") != source.user_id
            or any(raw.get(k) and raw[k] != source.user_id for k in ("user_id", "user"))
            or any(raw.get(k) and raw[k] != source.chat_id for k in ("channel_id", "channel"))
            or raw.get("channel_id" if slash else "channel") != source.chat_id):
        return False
    # MPIMs share their DM session. A G-prefixed id alone does not tell a
    # private channel from an MPIM, so require an explicit channel type there.
    kind = raw.get("channel_type")
    if source.chat_id.startswith("D"):
        if source.chat_type != "dm" or kind not in (None, "", "im"):
            return False
    elif (source.chat_type not in ("group", "channel", "thread")
          or kind not in (None, "", "channel", "group")
          or not (source.chat_id.startswith("C") or (source.chat_id.startswith("G") and kind == "group"))):
        return False
    return _slash(event, raw, command) if slash else _message(event, raw, gateway)


def claim(event) -> bool:
    """Consume a validated invocation once, across aliases and concurrent handlers."""
    raw = event.raw_message
    kind = "trigger_id" if "command" in raw else "ts"
    key = hashlib.sha256("\0".join((event.source.scope_id, event.source.chat_id, kind, raw[kind])).encode()).digest()
    with _lock:
        now = time.monotonic()
        while _seen:
            oldest = next(iter(_seen))
            if _seen[oldest] > now:
                break
            del _seen[oldest]
        if key in _seen or len(_seen) >= _MAX_EVENTS:
            return False
        _seen[key] = now + _REPLAY_SECONDS
        return True
