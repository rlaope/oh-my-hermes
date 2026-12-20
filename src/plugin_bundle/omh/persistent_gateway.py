"""Explicit Discord and Telegram controls for a gateway-owned Hermes goal.

The pre-dispatch hook can only rewrite this event. The native slash pipeline
still performs authorization, checks the busy turn and owns goal execution,
delivery and cancellation. Never run a command from the hook itself.
"""
from __future__ import annotations

from collections.abc import Mapping
import json
from pathlib import Path
import re
from typing import Any

from . import persistent_input, runtime_paths

_PREFIX = "[OMH Persistent] "
_COMMAND = re.compile(r"/persistent(?:\s|$)", re.IGNORECASE)
_NOTICES = {
    "disabled": persistent_input.DISABLED,
    "scope": "Use a private Discord or Telegram chat with the bot and type /persistent start <objective> directly.",
    "input": "Send /persistent start followed by a single-line objective of up to 3900 characters.",
    "busy": "This chat already has an objective. Check /goal status before changing it.",
    "none": "No matching persistent objective in this chat. Check /goal status.",
    "blocked": "Could not confirm this chat's goal state. Check /goal status. No new work was requested.",
    "budget": "No remaining turns. Check /goal status before deliberately giving the goal another budget.",
    "limits": "The native goal cannot enforce this profile's persistent limits. Check goals.max_turns and the spend limit.",
}


def command(raw_args: str = "", **_kwargs: Any) -> str:
    """Fallback for clients without rewrite support. Never reflect an objective into chat."""
    if raw_args in _NOTICES:
        return _NOTICES[raw_args]
    action, objective = persistent_input.parse(f"/persistent {raw_args}") or ("help", "")
    status = "Send /goal status to check the Hermes goal in this chat."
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
    return ("In a personal Discord or Telegram chat, use /persistent start <objective>, "
            "/persistent status, /persistent pause, /persistent resume or /persistent stop. "
            "Hermes runs the goal while its gateway is online. Stop clears future work. "
            "Use /stop to interrupt a running turn. In OMH or OMHER, /persistent background "
            "<objective> queues a separate Kanban task.")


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
    return platform in ("discord", "telegram") and isinstance(text, str) and bool(_COMMAND.match(text.strip()))


def _direct(event: object, source: object, gateway: object) -> bool:
    if (getattr(event, "allow_gateway_control", False) is not True
            or getattr(getattr(event, "message_type", None), "value", None) not in ("text", "command")
            or any(_field(event, k) for k in ("internal", "edit_revision", "media_urls", "reply_to_message_id",
                                              "reply_to_text", "_fifo_only", "_hermes_startup_restore_replay",
                                              "_turn_origin", "_restored_native_input"))
            or any(_field(source, k) for k in ("shared_session", "is_bot", "profile_route_rejected"))):
        return False
    uid = getattr(source, "user_id", None)
    raw = getattr(event, "raw_message", None)
    if not uid or not getattr(source, "chat_id", None) or not raw:
        return False
    # A rewritten command, rich preview, or forwarded payload must not stand in for the person's text.
    if _field(raw, "user") and not _field(raw, "author") and not _field(raw, "from_user"):
        data = _field(raw, "data")
        options = _field(data, "options")
        if _field(data, "name") != "persistent" or not isinstance(options, list) or len(options) != 1:
            return False
        option = options[0]
        value = _field(option, "value")
        if (_field(option, "name") != "args" or not isinstance(value, str)
                or value.strip() != event.text.strip()[len("/persistent"):].strip()):
            return False
    elif (_field(raw, "text") or _field(raw, "content") or "").strip() != event.text.strip():
        return False
    if not (getattr(event, "message_id", None) or _field(raw, "id")):
        return False
    if any(_field(raw, k) for k in ("forward_origin", "forward_date", "forward_from", "forward_from_chat",
                                    "is_automatic_forward", "message_snapshots", "webhook_id", "edit_date", "edited_at")):
        return False
    sender = _field(raw, "from_user") or _field(raw, "author") or _field(raw, "user")
    if (not sender or str(_field(sender, "id")) != str(uid) or _field(sender, "bot") or _field(sender, "is_bot")
            or (getattr(event, "user_id", None) and str(event.user_id) != str(uid))):
        return False
    if getattr(source, "chat_type", None) == "dm":
        return True
    # Shared threads are unsafe even when the gateway permits the sender.
    if getattr(source, "chat_type", None) not in ("thread", "group", "channel"):
        return False
    config = getattr(gateway, "config", None)
    if _field(config, "group_sessions_per_user") is not True:
        return False
    return not (_field(source, "thread_id") or _field(source, "prospective_thread_id")) or (
        _field(config, "thread_sessions_per_user") is True)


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
    if not _direct(event, source, gateway):
        return rewrite("/persistent scope")
    if gateway._is_user_authorized_for_source(source) is not True:
        return None
    if gateway._check_slash_access(source, "persistent") or gateway._check_slash_access(source, "goal"):
        return None
    home = Path(gateway._resolve_profile_home_for_source(source))
    text = event.text.strip()
    parsed = persistent_input.parse(text, policy=persistent_input.policy(home))
    if not parsed or parsed[0] in ("help", "invalid"):
        return None
    action, objective = parsed
    if action == "disabled":
        return rewrite("/persistent disabled")
    if action in ("start", "background") and (not objective or len(objective) > 3900
            or len(text.splitlines()) != 1 or any(ord(c) < 32 for c in objective)):
        return rewrite("/persistent input")
    key = gateway._session_key_for_source(source)
    if not key or not store:
        return rewrite("/persistent blocked")
    goal, other = _control(store, key)
    if action in ("start", "background"):
        if other or (goal and goal.get("status") not in ("done", "cleared")):
            return rewrite("/persistent busy")
        if not _limits_allow(home, gateway):
            return rewrite("/persistent limits")
        # -- keeps verbs such as clear, gate and resume literal. The prefix scopes subsequent controls.
        return rewrite("/goal -- " + _PREFIX + objective)
    if not str(goal.get("goal", "")).startswith(_PREFIX) or goal.get("status") == "cleared":
        return rewrite("/persistent none")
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
