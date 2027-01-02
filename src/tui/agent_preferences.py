"""Explicit TUI defaults. The selected homes identify a record, never its storage directory."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any

from ..paths import OmhPaths, user_home
from ..skin_pack import theme_names
from .gateway_contract import REASONING_LEVELS
from .live_sessions import _locked, _read_regular, _write_private

_SCHEMA = "omh_tui_agent_preferences/v1"
_MAX_BYTES = 64 * 1024
_AGENTS = ("hermes", "antigravity")
_CHOICES = {
    "default_agent": _AGENTS,
    "thought_level": REASONING_LEVELS,
    "theme": theme_names(),
    "hud": ("compact", "full"),
    "timestamps": ("on", "off"),
    "wallpaper": ("on", "off"),
}


def _profile(agent: str, account: str) -> str:
    if agent not in _AGENTS:
        raise ValueError("Choose hermes or antigravity.")
    if account != "main":
        from .antigravity_accounts import valid_name

        if agent != "antigravity" or not valid_name(account):
            raise ValueError("Invalid Antigravity account name.")
    return f"{agent}:{account}"


def _validate(values: dict[str, str], *, update: bool) -> None:
    if not isinstance(values, dict):
        raise ValueError("Expected a set of agent preferences.")
    for key, value in values.items():
        if (key not in _CHOICES and key != "model") or (key == "default_agent" and not update):
            raise ValueError("Unsupported agent preference.")
        if update and value == "":
            continue
        if not isinstance(value, str):
            raise ValueError(f"Expected text for {key}.")
        if key == "model":
            # One model ID, never flags, a command, a path or arbitrary text.
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+@:/-]{0,255}", value) or any(
                part in ("", ".", "..") for part in value.split("/")
            ):
                raise ValueError("Expected one model ID of at most 256 characters.")
        elif value not in _CHOICES[key]:
            raise ValueError(f"Choose {key} from {', '.join(_CHOICES[key])}.")


def _trusted(info: os.stat_result, *, private: bool) -> bool:
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return False
    return os.name != "posix" or (info.st_uid == os.getuid() and not info.st_mode & (0o077 if private else 0o022))


def _path(paths: OmhPaths, *, create: bool) -> Path:
    # OMH_HOME may be a checkout. Only the user's own store can opt in to a different foreground agent.
    home = user_home()
    pair = (paths.omh_home, paths.hermes_home)
    if not home or not home.is_absolute() or not all(path.is_absolute() for path in pair):
        raise ValueError("Agent preferences require absolute user, OMH and Hermes homes.")
    store = home / ".omh" / "tui" / "agent-preferences"
    for directory in (home, home / ".omh", store.parent, store):
        if create and directory != home:
            directory.mkdir(mode=0o700, exist_ok=True)
        info = directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or not _trusted(info, private=directory == store):
            raise OSError("Unsafe agent preferences directory.")
    identity = [os.path.normcase(os.path.realpath(path)) for path in pair]
    scope = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    return store / f"{scope}.json"


def _read(path: Path) -> dict[str, Any]:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {"schema_version": _SCHEMA, "scope": path.stem, "agents": {}}
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not _trusted(info, private=True):
        raise OSError("Unsafe agent preferences file.")
    raw = _read_regular(path, _MAX_BYTES)
    if raw is None or len(raw) > _MAX_BYTES:
        raise OSError("Cannot read agent preferences within the size limit.")
    try:
        record = json.loads(raw.decode("utf-8"))
    except RecursionError as error:
        raise ValueError("Invalid agent preferences.") from error
    if (not isinstance(record, dict) or record.keys() - {"schema_version", "scope", "default_agent", "agents"}
            or record.get("schema_version") != _SCHEMA or record.get("scope") != path.stem
            or ("default_agent" in record and record["default_agent"] not in _AGENTS)
            or not isinstance(record.get("agents"), dict)):
        raise ValueError("Invalid agent preferences.")
    for key, fields in record["agents"].items():
        agent, _, account = key.partition(":")
        _profile(agent, account)
        _validate(fields, update=False)
    return record


def load_preferences(paths: OmhPaths, agent: str, account: str = "main") -> dict[str, str]:
    """Read one agent's settings plus the pair's launch choice, without creating or repairing anything."""
    try:
        key = _profile(agent, account)
        record = _read(_path(paths, create=False))
    except (OSError, ValueError):
        return {}
    values = record["agents"].get(key, {})
    if "default_agent" in record:
        values["default_agent"] = record["default_agent"]
    return values


def save_preferences(paths: OmhPaths, agent: str, values: dict[str, str], account: str = "main") -> None:
    """Apply a validated patch under lock. Empty text clears a choice; never overwrite an unreadable record."""
    key = _profile(agent, account)
    _validate(values, update=True)
    if not values:
        return
    path = _path(paths, create=True)
    with _locked(path.parent) as held:
        if not held:
            raise OSError("Agent preferences are busy or unavailable.")
        record = _read(path)
        settings = record["agents"].setdefault(key, {})
        for name, value in values.items():
            target = record if name == "default_agent" else settings
            if value:
                target[name] = value
            else:
                target.pop(name, None)
        if not settings:
            record["agents"].pop(key)
        raw = (json.dumps(record, sort_keys=True, indent=2) + "\n").encode()
        if len(raw) > _MAX_BYTES:
            raise ValueError("Agent preferences exceed the size limit.")
        _write_private(path, raw)
