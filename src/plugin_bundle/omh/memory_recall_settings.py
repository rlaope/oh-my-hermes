"""The profile settings that quiet recall: `recall_line`, `recall_mode`, `recall_glyph` and `recent_work`.

They live beside `dreaming_mode` in the profile's own ``config.yaml``, at
``plugins.entries.omh.settings.<name>``, and are read the same way: fresh on
each call through `runtime_paths.plugin_setting_text`, so a change applies from
the next render without restarting Hermes.

- ``recall_line`` decides where Hermes' ``◫ OMH — recalled N memories`` line
  is shown. It never changes what the prefetch serves: on a surface it
  excludes, memory still reaches the turn and the prefetch receipt still
  records it.
- ``recall_mode`` decides whether memory reaches a turn unasked. ``auto`` is
  per-turn recall; ``on_demand`` serves no records or blocks per turn and
  leaves tool recall and saving alone; ``off`` also refuses tool recall.
- ``recall_glyph`` (or ``recall_glyph_<platform>``) sets the leading mark on
  the recall line. The default is ``◫`` (U+25EB, minimalist open-book glyph);
  messaging platforms can override it with a custom emoji token such as
  Discord's ``<:omh_book:ID>`` or Slack's ``:omh_book:``.

An unknown value, or a config this reader cannot follow, keeps the default and
says so (`issue`), like `memory_dreaming.read_dreaming_mode_setting`.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import runtime_paths

RECALL_LINE_SETTING = "recall_line"
RECALL_LINES = ("all", "console", "off")
# Owner decision 2026-11-03: the line stays on the operator's own screen
# (CLI, TUI, Desktop) and is not posted into Discord or Slack.
DEFAULT_RECALL_LINE = "console"

RECALL_MODE_SETTING = "recall_mode"
RECALL_MODES = ("auto", "on_demand", "off")
DEFAULT_RECALL_MODE = "auto"

RECALL_GLYPH_SETTING = "recall_glyph"
# Minimalist thin-line open-book / two-page glyph (U+25EB): renders cleanly
# across terminals, desktop, Discord, Slack and Telegram without color-emoji
# clutter or missing tofu boxes.
DEFAULT_RECALL_GLYPH = "◫"
RECALL_GLYPH_SURFACES = ("default", "console", "discord", "slack", "telegram")
_CONSOLE_SURFACES = frozenset({"cli", "tui", "desktop"})
_PLATFORM_KEY_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
_RECALL_GLYPH_MAX_CHARS = 64

# Whether a session's first pack lists the episodes approved today and
# yesterday (`memory_recent_work`), on an attended operator console only.
RECENT_WORK_SETTING = "recent_work"
RECENT_WORK_VALUES = ("on", "off")
DEFAULT_RECENT_WORK = "on"

RECALL_SETTING_UNRECOGNIZED = "recall_setting_unrecognized"
# `off` written bare is a YAML false, and `hermes config set ... off` stores it
# as `false`; the false spellings all mean the profile chose `off`.
_OFF_SPELLINGS = frozenset({"off", "false", "no"})
_RAW_DISPLAY_CHARS = 64


def read_recall_line_setting(hermes_home: str | Path | None) -> dict[str, object]:
    """``{"value", "raw", "recognized"}`` for this profile's `recall_line`, plus ``issue``/``reason`` when unread."""
    return _read_setting(hermes_home, RECALL_LINE_SETTING, RECALL_LINES, DEFAULT_RECALL_LINE)


def read_recall_mode_setting(hermes_home: str | Path | None) -> dict[str, object]:
    """``{"value", "raw", "recognized"}`` for this profile's `recall_mode`, plus ``issue``/``reason`` when unread."""
    return _read_setting(hermes_home, RECALL_MODE_SETTING, RECALL_MODES, DEFAULT_RECALL_MODE)


def read_recent_work_setting(hermes_home: str | Path | None) -> dict[str, object]:
    """``{"value", "raw", "recognized"}`` for this profile's `recent_work`, plus ``issue``/``reason`` when unread."""
    return _read_setting(hermes_home, RECENT_WORK_SETTING, RECENT_WORK_VALUES, DEFAULT_RECENT_WORK)


def normalize_recall_glyph_platform(platform: str | None) -> str:
    """Normalized lowercase platform key, or '' when unset/invalid."""
    norm = str(platform or "").strip().lower().replace("-", "_")
    return norm if _PLATFORM_KEY_RE.match(norm) else ""


def recall_glyph_setting_name(platform: str | None = None) -> str:
    """Config leaf key under `plugins.entries.omh.settings`: `recall_glyph` or `recall_glyph_<platform>`."""
    norm = normalize_recall_glyph_platform(platform)
    if not norm or norm == "default":
        return RECALL_GLYPH_SETTING
    return f"{RECALL_GLYPH_SETTING}_{norm}"


def validate_recall_glyph(value: str) -> str:
    """Normalize and validate one recall glyph string; raises ValueError when unusable."""
    if not isinstance(value, str):
        raise ValueError("recall glyph must be a string")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("recall glyph must not be blank")
    if len(cleaned) > _RECALL_GLYPH_MAX_CHARS:
        raise ValueError(f"recall glyph must be at most {_RECALL_GLYPH_MAX_CHARS} characters")
    if any(ch in "\r\n\t'" or not ch.isprintable() for ch in cleaned):
        raise ValueError("recall glyph must be a single printable line without single quotes")
    return cleaned


def read_recall_glyph_setting(hermes_home: str | Path | None, platform: str = "") -> dict[str, object]:
    """``{"value", "raw", "source", "recognized"}`` for this profile's recall glyph on `platform`.

    Resolution order:
    1. Flat platform override ``recall_glyph_<platform>`` (or nested ``recall_glyph.<platform>``)
    2. For console platforms (``cli``, ``tui``, ``desktop``), ``recall_glyph_console`` / ``recall_glyph.console``
    3. Default override: scalar ``recall_glyph`` or nested ``recall_glyph.default``
    4. Built-in ``DEFAULT_RECALL_GLYPH`` (``◫``)
    """
    norm = normalize_recall_glyph_platform(platform)
    if hermes_home is None:
        return {"value": DEFAULT_RECALL_GLYPH, "raw": None, "source": "builtin", "recognized": True}
    try:
        text = (Path(hermes_home).expanduser() / "config.yaml").read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"value": DEFAULT_RECALL_GLYPH, "raw": None, "source": "builtin", "recognized": True}
    except (OSError, ValueError):
        return {**_unrecognized(DEFAULT_RECALL_GLYPH, None, "config_unreadable"), "source": "builtin"}

    try:
        resolved = _resolve_glyph_from_config(text, norm)
    except runtime_paths.RuntimeBindingError:
        return {**_unrecognized(DEFAULT_RECALL_GLYPH, None, "config_unreadable"), "source": "builtin"}
    if resolved is None:
        return {"value": DEFAULT_RECALL_GLYPH, "raw": None, "source": "builtin", "recognized": True}
    source, raw_value = resolved
    raw = "".join(ch for ch in raw_value if ch.isprintable())[:_RAW_DISPLAY_CHARS]
    try:
        cleaned = validate_recall_glyph(raw_value)
    except ValueError:
        return {**_unrecognized(DEFAULT_RECALL_GLYPH, raw, "invalid_glyph"), "source": "builtin"}
    return {"value": cleaned, "raw": raw, "source": source, "recognized": True}


def configured_recall_glyph(hermes_home: str | Path | None, platform: str = "") -> str:
    """Resolved recall glyph string for `platform`, always falling back to `DEFAULT_RECALL_GLYPH`."""
    return str(read_recall_glyph_setting(hermes_home, platform)["value"])


def _resolve_glyph_from_config(config_text: str, norm_platform: str) -> tuple[str, str] | None:
    # 1. Flat platform-specific key (`recall_glyph_discord`, `recall_glyph_slack`, ...)
    if norm_platform and norm_platform != "default":
        flat_key = f"{RECALL_GLYPH_SETTING}_{norm_platform}"
        written = runtime_paths.plugin_setting_text(config_text, flat_key)
        if written is not None and written.strip():
            return flat_key, written

    # Inspect `recall_glyph` itself: may be a scalar string, a flow mapping, a block mapping header (None), or absent.
    base_written = runtime_paths.plugin_setting_text(config_text, RECALL_GLYPH_SETTING)
    inline_map = _parse_inline_glyph_map(base_written) if base_written is not None else None
    is_block_map = base_written is None

    def _nested_lookup(subkey: str) -> str | None:
        if inline_map is not None:
            return inline_map.get(subkey)
        if not is_block_map:
            return None
        for section in ("settings", "config"):
            found = runtime_paths.config_scalar_text(
                config_text, ("plugins", "entries", "omh", section, RECALL_GLYPH_SETTING, subkey)
            )
            if found is not None and found.strip():
                return found
        return None

    # 1b. Nested mapping key `recall_glyph.<platform>`
    if norm_platform and norm_platform != "default":
        nested = _nested_lookup(norm_platform)
        if nested is not None and nested.strip():
            return f"{RECALL_GLYPH_SETTING}.{norm_platform}", nested

    # 2. Console group fallback for cli / tui / desktop
    if norm_platform in _CONSOLE_SURFACES:
        console_flat = f"{RECALL_GLYPH_SETTING}_console"
        written = runtime_paths.plugin_setting_text(config_text, console_flat)
        if written is not None and written.strip():
            return console_flat, written
        nested_console = _nested_lookup("console")
        if nested_console is not None and nested_console.strip():
            return f"{RECALL_GLYPH_SETTING}.console", nested_console

    # 3. Default override: scalar `recall_glyph` or nested `recall_glyph.default`
    if base_written is not None and inline_map is None and base_written.strip():
        return RECALL_GLYPH_SETTING, base_written
    nested_default = _nested_lookup("default")
    if nested_default is not None and nested_default.strip():
        return f"{RECALL_GLYPH_SETTING}.default", nested_default
    return None


def _parse_inline_glyph_map(raw: str) -> dict[str, str] | None:
    """Parse a simple single-line YAML flow mapping like ``{default: '◫', discord: '<:omh_book:1>'}``."""
    stripped = raw.strip()
    if not (stripped.startswith("{") and stripped.endswith("}")):
        return None
    inner = stripped[1:-1].strip()
    if not inner:
        return {}
    result: dict[str, str] = {}
    # Split on commas outside single/double quotes.
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    for ch in inner:
        if quote is not None:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in {"'", '"'}:
            quote = ch
            buf.append(ch)
        elif ch == ",":
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if quote is not None:
        raise runtime_paths.RuntimeBindingError("unterminated quote in recall_glyph mapping")
    parts.append("".join(buf))
    for part in parts:
        item = part.strip()
        if not item:
            continue
        key, sep, val = item.partition(":")
        if not sep:
            raise runtime_paths.RuntimeBindingError("malformed entry in recall_glyph mapping")
        k = normalize_recall_glyph_platform(key.strip().strip("'\""))
        if not k:
            continue
        v = val.strip()
        if len(v) >= 2 and v[0] in {"'", '"'} and v[-1] == v[0]:
            v = v[1:-1]
        if v and v.lower() not in {"~", "null"}:
            result[k] = v
    return result


def recent_work_enabled(hermes_home: str | Path | None) -> bool:
    return read_recent_work_setting(hermes_home)["value"] == "on"


def configured_recall_line(hermes_home: str | Path | None) -> str:
    return str(read_recall_line_setting(hermes_home)["value"])


def configured_recall_mode(hermes_home: str | Path | None) -> str:
    return str(read_recall_mode_setting(hermes_home)["value"])


def per_turn_recall_enabled(policy: dict[str, object], hermes_home: str | Path | None) -> bool:
    """Whether a turn is served records unasked: the policy allows recall and `hermes_home`'s `recall_mode` is `auto`.

    The one rule for the provider's per-turn render and for the capture hint's
    "recalls"; tool recall refuses only under `off`, which it checks itself.
    """
    return bool(policy.get("recall_enabled", True)) and configured_recall_mode(hermes_home) == "auto"


def recall_line_shown(recall_line: str, platform: str, console_platforms: frozenset[str]) -> bool:
    """Whether Hermes may show the recall line on `platform` under `recall_line`."""
    if recall_line == "all":
        return True
    if recall_line == "console":
        return platform in console_platforms
    return False


def _read_setting(hermes_home: str | Path | None, name: str, values: tuple[str, ...], default: str) -> dict[str, object]:
    if hermes_home is None:
        return {"value": default, "raw": None, "recognized": True}
    try:
        text = (Path(hermes_home).expanduser() / "config.yaml").read_text(encoding="utf-8")
    except FileNotFoundError:
        return {"value": default, "raw": None, "recognized": True}
    except (OSError, ValueError):
        return _unrecognized(default, None, "config_unreadable")
    try:
        written = runtime_paths.plugin_setting_text(text, name)
    except runtime_paths.RuntimeBindingError:
        return _unrecognized(default, None, "config_unreadable")
    if written is None:
        return {"value": default, "raw": None, "recognized": True}
    raw = "".join(character for character in written if character.isprintable())[:_RAW_DISPLAY_CHARS]
    spelled = written.strip().lower()
    if spelled in _OFF_SPELLINGS and "off" in values:
        return {"value": "off", "raw": raw, "recognized": True}
    if spelled in values:
        return {"value": spelled, "raw": raw, "recognized": True}
    return _unrecognized(default, raw, "unknown_value")


def _unrecognized(default: str, raw: str | None, reason: str) -> dict[str, object]:
    return {"value": default, "raw": raw, "recognized": False, "issue": RECALL_SETTING_UNRECOGNIZED, "reason": reason}
