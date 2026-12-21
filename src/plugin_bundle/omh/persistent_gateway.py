"""Direct Discord, Slack and Telegram commands for a persistent Hermes worker.

Pre-dispatch sees the original platform event but precedes native authorization.
It can issue a one-use ticket, never create work. The registered slash handler
receives the authorized source but no raw event. Only their intersection can
control the sender's task. Existing native goals retain their original controls.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from typing import Any

from . import messenger_gate, persistent_chat, persistent_input, persistent_outcome, runtime_paths, slack_workflow_event

WORKFLOW_PLATFORMS = frozenset({"discord", "slack", "telegram"})
_PREFIX = "[OMH Persistent] "
_COMMAND = re.compile(r"/persistent(?:\s|$)", re.IGNORECASE)
_NOTICES = {
    "disabled": persistent_input.DISABLED,
    "access": "This profile requires access to /persistent, /goal and /kanban for background work.",
    "scope": ("Use a DM or sender-isolated chat and type /persistent start <objective> directly. "
              "No change confirmed."),
    "input": "Send /persistent start followed by a single-line objective of up to 3900 characters.",
    "busy": "This chat already has an objective. Check /goal status before changing it.",
    "blocked": "Could not confirm this chat's goal state. Check /goal status. No new work was requested.",
    "budget": "No remaining turns. Check /goal status before deliberately giving the goal another budget.",
    "limits": "The native goal cannot enforce this profile's persistent limits. Check goals.max_turns and the spend limit.",
}


@dataclass(frozen=True, repr=False)
class _Ticket:
    expires: float
    source: object
    session_key: str
    gateway: object
    store: object
    home: Path
    scope: str
    action: str
    objective: str


_pending: dict[str, _Ticket] = {}
_lock = threading.Lock()
_UNCONFIRMED = "No change confirmed. Check /persistent status or Hermes Kanban before retrying."


def _scope(source: object, key: str, home: Path) -> str:
    identity = [str(home), key, source.platform.value, str(source.chat_id), str(source.user_id),
                str(_field(source, "thread_id") or ""), str(_field(source, "scope_id") or "")]
    if source.platform.value == "slack":
        identity.append(source.chat_type)
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def _issue(ticket: _Ticket) -> dict[str, str]:
    with _lock:
        for key in list(_pending):
            if _pending[key].expires <= time.monotonic():
                del _pending[key]
        if len(_pending) >= 64:
            return rewrite("/persistent blocked")
        token = secrets.token_hex(16)
        _pending[token] = ticket
    return rewrite("/persistent admit " + token)


def _redeem(token: str, source: object, session_key: str, platform: str) -> str:
    with _lock:
        ticket = _pending.pop(token, None)
    if (ticket is None or ticket.expires <= time.monotonic() or source is not ticket.source
            or platform != source.platform.value or session_key != ticket.session_key or not _owned()):
        return _UNCONFIRMED
    gateway, home, action = ticket.gateway, ticket.home, ticket.action
    if (not _isolated(source, gateway) or gateway._is_user_authorized_for_source(source) is not True
            or _scope(source, session_key, home) != ticket.scope
            or gateway._session_key_for_source(source) != session_key
            or Path(gateway._resolve_profile_home_for_source(source)) != home
            or any(gateway._check_slash_access(source, name) or gateway._hm_quick_command(name)[1] is not None
                   for name in ("persistent", "kanban", "goal"))):
        return _NOTICES["access"]
    if action in ("start", "background", "resume"):
        if messenger_gate.workflow_muted(source):
            return _UNCONFIRMED
        if persistent_input.policy(home) == "off":
            return _NOTICES["disabled"]
        goal, other = _control(ticket.store, session_key)
        if other or (goal and goal["status"] not in ("done", "cleared")):
            return _NOTICES["busy"]
    if action in persistent_outcome.ACTIONS:
        if persistent_input.policy(home) == "off":
            return _NOTICES["disabled"]
        thread = _field(source, "thread_id")  # the wake goes back to this chat, whatever the cron default
        deliver = f"{platform}:{source.chat_id}" + (f":{thread}" if thread else "")
        return persistent_outcome.handle(home, action, ticket.objective, deliver=deliver)
    return persistent_chat.execute(home, source, ticket.scope, action, ticket.objective)


def command(raw_args: str = "", *, source=None, session_key="", platform="", **_kwargs: Any) -> str:
    """Only a freshly admitted event can mutate a task. Other clients get guidance."""
    reply = _command_reply(raw_args, source, session_key, platform)
    if platform == "slack" and "/persistent" in reply:
        if getattr(source, "thread_id", None):
            return reply + " In this Slack thread, mention the bot before each /persistent command."
        return reply.replace("/persistent", "/hermes persistent")
    return reply


def _command_reply(raw_args: str, source: object, session_key: str, platform: str) -> str:
    if raw_args.startswith("admit "):
        try:
            return _redeem(raw_args[6:], source, session_key, platform)
        except (ImportError, OSError, AttributeError, KeyError, TypeError, ValueError, RuntimeError, sqlite3.Error):
            return _UNCONFIRMED
    if raw_args in _NOTICES:
        return _NOTICES[raw_args]
    if platform in WORKFLOW_PLATFORMS and raw_args and raw_args != "help":
        return ("No change confirmed. Retry /persistent when this chat is idle. "
                "If this gateway lacks background support, update Hermes and OMH. "
                "For legacy goals check /goal status before using /goal pause or /goal clear.")
    action, objective = persistent_input.parse(f"/persistent {raw_args}") or ("help", "")
    status = ("Wait for this chat to be idle and retry /persistent. For a legacy Hermes goal, "
              "use /goal status to confirm the goal in this chat.")
    if action == "status":
        return status
    if action in ("start", "background") and objective:
        return (f"No goal started. {status} To set a new goal, send /goal -- <objective> "
                "and replace <objective> with your request. This replaces any existing goal and its gates.")
    control = {"pause": "pause", "resume": "resume", "stop": "clear"}.get(action)
    if control:
        reason = {"stop": "The goal has not been stopped.", "pause": "The goal has not been paused.",
                  "resume": "The goal has not been resumed."}[action]
        hint = {"stop": " Use /stop to interrupt the current turn too.",
                "pause": "", "resume": " Native resume grants a fresh budget."}[action]
        return f"{reason} {status} If it is the intended goal, send /goal {control}.{hint}"
    return ("In a DM or sender-isolated chat on Discord, Slack or Telegram, use /persistent start <objective>, "
            "/persistent status, /persistent pause, /persistent resume or /persistent stop. "
            "Hermes runs the task in Kanban while the gateway is online. Include all necessary context "
            "and a durable destination for files. Use /stop to interrupt a running chat turn.")


def _owned() -> bool:
    # A different plugin may already own this unprefixed name.
    try:
        from hermes_cli.plugins import get_plugin_command_handler
    except ImportError:
        return False
    return get_plugin_command_handler("persistent") is command


def _field(target: object, name: str) -> Any:
    return target.get(name) if isinstance(target, Mapping) else getattr(target, name, None)


def candidate(event: object) -> bool:
    text = getattr(event, "text", None)
    source = getattr(event, "source", None)
    platform = getattr(getattr(source, "platform", None), "value", None)
    return platform in WORKFLOW_PLATFORMS and isinstance(text, str) and bool(_COMMAND.match(text.strip()))


def claim_event(event: object) -> bool:
    """After checking the original command and permissions, drop a repeated Slack delivery."""
    return event.source.platform.value != "slack" or slack_workflow_event.claim(event)


def _isolated(source: object, gateway: object) -> bool:
    if any(_field(source, k) for k in ("shared_session", "is_bot", "profile_route_rejected",
                                       "delivered_via_upstream_relay", "detached_route")):
        return False
    if getattr(source, "chat_type", None) == "dm":
        return True
    if getattr(source, "chat_type", None) not in ("thread", "group", "channel"):
        return False
    config = getattr(gateway, "config", None)
    if _field(config, "group_sessions_per_user") is not True:
        return False
    return not (_field(source, "thread_id") or _field(source, "prospective_thread_id")) or (
        _field(config, "thread_sessions_per_user") is True)


def direct_event(event: object, source: object, gateway: object, *, command: str = "persistent") -> bool:
    """Only a directly typed command, or its matching native slash interaction, can be rewritten."""
    if (getattr(event, "allow_gateway_control", False) is not True
            or getattr(getattr(event, "message_type", None), "value", None) not in ("text", "command")
            or any(_field(event, k) for k in ("internal", "edit_revision", "media_urls",
                                              "reply_to_text", "_fifo_only", "_hermes_startup_restore_replay",
                                              "_turn_origin", "_restored_native_input"))
            or source is not getattr(event, "source", None) or not _isolated(source, gateway)):
        return False
    uid = getattr(source, "user_id", None)
    raw = getattr(event, "raw_message", None)
    if (not uid or not getattr(source, "chat_id", None) or not raw
            or (getattr(event, "user_id", None) and str(event.user_id) != str(uid))
            or any(_field(raw, k) for k in ("forward_origin", "forward_date", "forward_from", "forward_from_chat",
                                             "is_automatic_forward", "message_snapshots", "webhook_id", "edit_date",
                                             "edited_at"))):
        return False
    if source.platform.value == "slack":
        return slack_workflow_event.direct(event, gateway, command)
    if getattr(event, "reply_to_message_id", None):
        return False
    # A rewritten command, rich preview, or forwarded payload must not stand in for the person's text.
    if _field(raw, "user") and not _field(raw, "author") and not _field(raw, "from_user"):
        data = _field(raw, "data")
        options = _field(data, "options")
        if _field(data, "name") != command or not isinstance(options, list) or len(options) != 1:
            return False
        option = options[0]
        value = _field(option, "value")
        if (_field(option, "name") != "args" or not isinstance(value, str)
                or value.strip() != event.text.strip()[len(command) + 1:].strip()):
            return False
    elif (_field(raw, "text") or _field(raw, "content") or "").strip() != event.text.strip():
        return False
    if not (getattr(event, "message_id", None) or _field(raw, "id")):
        return False
    sender = _field(raw, "from_user") or _field(raw, "author") or _field(raw, "user")
    return bool(sender and str(_field(sender, "id")) == str(uid)
                and not _field(sender, "bot") and not _field(sender, "is_bot"))


def _control(store: object, key: str) -> tuple[dict[str, Any], bool]:
    """Read the same profile partition and current compression segment as Hermes control_snapshot."""
    resolved = store.resolve_session_id_for_key(key)
    if resolved is None:
        if store._persistence_for_key(key) is None:
            raise ValueError("unavailable profile store")
        return {}, False
    session, db = resolved
    target = db.lineage.tip(session)
    if not target:
        raise ValueError("missing session")
    def read(kind: str) -> dict[str, Any]:
        raw = db.state_meta.get(kind + ":" + target)
        if raw is None:
            return {}
        row = json.loads(raw)
        if not isinstance(row, dict) or not isinstance(row.get("status"), str):
            raise ValueError("invalid control")
        return row
    return read("goal"), any(read(kind).get("status") == "active" for kind in ("loop", "heartbeat"))


def _limits_allow(home: Path, gateway: object, remaining: int | None = None) -> bool:
    try:
        config = (home / "config.yaml").read_text(encoding="utf-8")
    except FileNotFoundError:
        config = ""
    native = gateway._goal_max_turns_from_config()
    if type(native) is not int or (remaining is not None and remaining > native):
        return False
    rounds = runtime_paths.plugin_setting_text(config, "persistent_max_rounds")
    return (0 < native <= 1000 and (rounds is None or native <= int(rounds) <= 500)
            and runtime_paths.plugin_setting_text(config, "persistent_max_spend_usd") is None)


def route(event: object, gateway: object, store: object) -> dict[str, str] | None:
    """Resolve an explicit command off the event loop. No sender, no rewrite to an executable command."""
    if not candidate(event) or not _owned():
        return None
    try:
        # A profile-level quick command takes precedence over a plugin or a built-in.
        # Never redirect a goal request to a user-defined alias or shell command.
        if gateway._hm_quick_command("persistent")[1] is not None:
            return None
        if gateway._hm_quick_command("goal")[1] is not None:
            return rewrite("/persistent blocked")
        return _route(event, gateway, store)
    except (OSError, AttributeError, KeyError, TypeError, ValueError, OverflowError, RuntimeError):
        return rewrite("/persistent blocked")


def rewrite(text: str) -> dict[str, str]:
    return {"action": "rewrite", "text": text}


def _route(event: object, gateway: object, store: object) -> dict[str, str] | None:
    source = event.source
    if not direct_event(event, source, gateway):
        return rewrite("/persistent scope")
    if gateway._is_user_authorized_for_source(source) is not True:
        return None
    if gateway._check_slash_access(source, "persistent") or gateway._check_slash_access(source, "goal"):
        return None
    home = Path(gateway._resolve_profile_home_for_source(source))
    text = event.text.strip()
    parsed = persistent_input.parse(text, policy=persistent_input.policy(home))
    if not parsed or parsed[0] in ("help", "invalid", "task"):
        return None
    action, objective = parsed
    if action in ("start", "background", "resume") and messenger_gate.workflow_muted(source):
        return {"action": "skip", "reason": "muted_workflow"}
    if action == "disabled":
        return rewrite("/persistent disabled")
    if action in ("start", "background", "outcome") and (not objective or len(objective) > 3900
            or len(text.splitlines()) != 1 or any(ord(c) < 32 for c in objective)):
        return rewrite("/persistent input")
    key = gateway._session_key_for_source(source)
    if not key or not store:
        return rewrite("/persistent blocked")
    if not claim_event(event):
        return {"action": "skip", "reason": "duplicate_workflow_event"}
    goal, other = _control(store, key)
    if action in ("start", "background"):
        if other or (goal and goal.get("status") not in ("done", "cleared")):
            return rewrite("/persistent busy")
    legacy = goal.get("status") in ("active", "paused") and str(goal.get("goal", "")).startswith(_PREFIX)
    if not legacy:
        if gateway._check_slash_access(source, "kanban") or gateway._hm_quick_command("kanban")[1] is not None:
            return rewrite("/persistent access")
        return _issue(_Ticket(time.monotonic() + 30.0, source, key, gateway, store, home,
                              _scope(source, key, home), action, objective))
    if action == "status":
        return rewrite("/goal status")
    if action == "resume":
        if other or goal.get("status") != "paused":
            return rewrite("/persistent busy")
        used, maximum = goal.get("turns_used"), goal.get("max_turns")
        if type(used) is not int or type(maximum) is not int or not 0 <= used < maximum <= 1000:
            return rewrite("/persistent budget")
        if not _limits_allow(home, gateway, maximum - used):
            return rewrite("/persistent limits")
        # Native resume without N grants a fresh full budget. Preserve only what remains.
        return rewrite(f"/goal resume {maximum - used}")
    if action == "pause":
        return rewrite("/goal pause" if goal.get("status") == "active" else "/goal status")
    return rewrite("/goal clear") if action == "stop" else None
