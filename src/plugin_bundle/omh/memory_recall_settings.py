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
_UNQUOTED_YAML_INDICATORS = frozenset("{}[]|>*&!%@`,?")
_LINE_BREAK = re.compile(r"\r\n|\r|\n")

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
    lines = _LINE_BREAK.split(config_text)
    # 1. Flat platform-specific key (`recall_glyph_discord`, `recall_glyph_slack`, ...)
    if norm_platform and norm_platform != "default":
        flat_key = f"{RECALL_GLYPH_SETTING}_{norm_platform}"
        _section, kind, payload = _read_plugin_glyph_entry(lines, flat_key, allow_flow_map=False)
        if kind == "scalar" and isinstance(payload, str) and payload.strip():
            return flat_key, payload

    # Inspect `recall_glyph` itself: quoted scalar, unquoted scalar, flow map, explicit null, empty (block map header), or absent.
    base_section, base_kind, base_payload = _read_plugin_glyph_entry(lines, RECALL_GLYPH_SETTING, allow_flow_map=True)

    def _nested_lookup(subkey: str) -> str | None:
        if base_kind == "map" and isinstance(base_payload, dict):
            return base_payload.get(subkey)
        if base_kind != "empty" or base_section is None:
            return None
        found, raw_leaf = _scan_block_raw_leaf(
            lines, ("plugins", "entries", "omh", base_section, RECALL_GLYPH_SETTING, subkey)
        )
        if not found:
            return None
        nested_kind, nested_payload = _parse_glyph_leaf(raw_leaf, allow_flow_map=False)
        if nested_kind == "scalar" and isinstance(nested_payload, str) and nested_payload.strip():
            return nested_payload
        return None

    # 1b. Nested mapping key `recall_glyph.<platform>`
    if norm_platform and norm_platform != "default":
        nested = _nested_lookup(norm_platform)
        if nested is not None and nested.strip():
            return f"{RECALL_GLYPH_SETTING}.{norm_platform}", nested

    # 2. Console group fallback for cli / tui / desktop
    if norm_platform in _CONSOLE_SURFACES:
        console_flat = f"{RECALL_GLYPH_SETTING}_console"
        _section, kind, payload = _read_plugin_glyph_entry(lines, console_flat, allow_flow_map=False)
        if kind == "scalar" and isinstance(payload, str) and payload.strip():
            return console_flat, payload
        nested_console = _nested_lookup("console")
        if nested_console is not None and nested_console.strip():
            return f"{RECALL_GLYPH_SETTING}.console", nested_console

    # 3. Default override: scalar `recall_glyph` or nested `recall_glyph.default`
    if base_kind == "scalar" and isinstance(base_payload, str) and base_payload.strip():
        return RECALL_GLYPH_SETTING, base_payload
    nested_default = _nested_lookup("default")
    if nested_default is not None and nested_default.strip():
        return f"{RECALL_GLYPH_SETTING}.default", nested_default
    return None


def _read_plugin_glyph_entry(
    lines: list[str], key: str, *, allow_flow_map: bool
) -> tuple[str | None, str, object]:
    for section in ("settings", "config"):
        found, raw_leaf = _scan_block_raw_leaf(lines, ("plugins", "entries", "omh", section, key))
        if found:
            kind, payload = _parse_glyph_leaf(raw_leaf, allow_flow_map=allow_flow_map)
            return section, kind, payload
    return None, "absent", None


def _scan_block_raw_leaf(lines: list[str], key_path: tuple[str, ...]) -> tuple[bool, str]:
    """Follow one nested block-YAML key path and return ``(found, raw_text_after_colon)``."""
    start, stop, parent_indent = 0, len(lines), -1
    for depth, key in enumerate(key_path):
        child_indent = None
        found_at = None
        merge_key = False
        for index in range(start, stop):
            line = lines[index]
            body = line.strip()
            if not body or body.startswith("#"):
                continue
            indent = len(line) - len(line.lstrip(" \t"))
            if "\t" in line[:indent]:
                raise runtime_paths.RuntimeBindingError("OMH profile configuration is tab-indented; YAML indents with spaces")
            if indent <= parent_indent:
                stop = index
                break
            if child_indent is None:
                child_indent = indent
            if indent != child_indent:
                continue
            name, separator, rest = body.partition(":")
            if not separator or (rest and not rest[0].isspace()):
                continue
            name = name.strip().strip("'\"")
            if name == key:
                found_at = index
            elif name == "<<":
                merge_key = True
        if found_at is None:
            if merge_key:
                raise runtime_paths.RuntimeBindingError("OMH profile configuration uses a YAML merge key this reader cannot follow")
            return False, ""
        raw_rest = lines[found_at].partition(":")[2]
        if depth == len(key_path) - 1:
            return True, raw_rest
        quoted, value = runtime_paths._yaml_scalar(raw_rest)
        if quoted or value.startswith("*") or key_path[-1] in value:
            raise runtime_paths.RuntimeBindingError("OMH profile configuration uses an inline shape this reader cannot follow")
        if value:
            return False, ""
        start, parent_indent = found_at + 1, child_indent
    return False, ""


def _parse_strict_quoted(raw: str) -> str:
    """Parse one single- or double-quoted YAML scalar, rejecting trailing tokens or unterminated quotes."""
    quote = raw[0]
    chars: list[str] = []
    idx = 1
    n = len(raw)
    closed = False
    while idx < n:
        ch = raw[idx]
        if quote == "'":
            if ch == "'":
                if idx + 1 < n and raw[idx + 1] == "'":
                    chars.append("'")
                    idx += 2
                    continue
                idx += 1
                closed = True
                break
            chars.append(ch)
            idx += 1
        else:
            if ch == "\\":
                if idx + 1 >= n:
                    raise runtime_paths.RuntimeBindingError("unterminated escape in quoted recall_glyph")
                nxt = raw[idx + 1]
                chars.append({"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}.get(nxt, nxt))
                idx += 2
                continue
            if ch == '"':
                idx += 1
                closed = True
                break
            chars.append(ch)
            idx += 1
    if not closed:
        raise runtime_paths.RuntimeBindingError("unterminated quote in recall_glyph setting")
    remainder = raw[idx:]
    stripped_rem = remainder.strip()
    if stripped_rem and not (stripped_rem.startswith("#") and (not remainder or remainder[0].isspace())):
        raise runtime_paths.RuntimeBindingError("unexpected trailing token after quoted recall_glyph")
    return "".join(chars)


def _parse_glyph_leaf(raw_after_colon: str, *, allow_flow_map: bool) -> tuple[str, object]:
    """Classify one YAML leaf as ``('empty'|'null'|'scalar'|'map', payload)``."""
    stripped = raw_after_colon.strip()
    if not stripped or stripped.startswith("#"):
        return "empty", None
    if stripped[0] in {"'", '"'}:
        return "scalar", _parse_strict_quoted(stripped)
    value = re.split(r"\s#", stripped, maxsplit=1)[0].rstrip()
    if not value:
        return "empty", None
    if value.lower() in {"~", "null"}:
        return "null", None
    if allow_flow_map and value.startswith("{"):
        return "map", _parse_inline_glyph_map(value)
    if value[0] in _UNQUOTED_YAML_INDICATORS:
        raise runtime_paths.RuntimeBindingError("OMH recall_glyph setting uses unsupported YAML syntax")
    return "scalar", value


def _split_flow_top_level(text: str, delimiter: str) -> list[str]:
    """Split `text` on `delimiter` outside single/double quotes (handling YAML escapes)."""
    parts: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    idx = 0
    n = len(text)
    while idx < n:
        ch = text[idx]
        if quote == "'":
            buf.append(ch)
            if ch == "'":
                if idx + 1 < n and text[idx + 1] == "'":
                    buf.append("'")
                    idx += 2
                    continue
                quote = None
            idx += 1
            continue
        if quote == '"':
            buf.append(ch)
            if ch == "\\":
                if idx + 1 >= n:
                    raise runtime_paths.RuntimeBindingError("unterminated escape in recall_glyph mapping")
                buf.append(text[idx + 1])
                idx += 2
                continue
            if ch == '"':
                quote = None
            idx += 1
            continue
        if ch in {"'", '"'}:
            quote = ch
            buf.append(ch)
        elif ch == delimiter:
            parts.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        idx += 1
    if quote is not None:
        raise runtime_paths.RuntimeBindingError("unterminated quote in recall_glyph mapping")
    parts.append("".join(buf))
    return parts


def _parse_inline_glyph_map(raw: str) -> dict[str, str]:
    """Parse a strict single-line YAML flow mapping like ``{default: '◫', discord: '<:omh_book:1>'}``."""
    stripped = raw.strip()
    if not (stripped.startswith("{") and stripped.endswith("}")):
        raise runtime_paths.RuntimeBindingError("unclosed flow mapping in recall_glyph setting")
    inner = stripped[1:-1].strip()
    if not inner:
        return {}
    result: dict[str, str] = {}
    parts = _split_flow_top_level(inner, ",")
    for idx, part in enumerate(parts):
        item = part.strip()
        if not item:
            if idx == len(parts) - 1 and idx > 0:
                continue
            raise runtime_paths.RuntimeBindingError("empty entry in recall_glyph mapping")
        # Split on the first ':' outside quotes.
        colon_at = _find_unquoted_colon(item)
        if colon_at < 0:
            raise runtime_paths.RuntimeBindingError("malformed entry in recall_glyph mapping")
        raw_key = item[:colon_at].strip()
        raw_val = item[colon_at + 1 :].strip()
        if not raw_key:
            raise runtime_paths.RuntimeBindingError("missing key in recall_glyph mapping")
        if raw_key[0] in {"'", '"'}:
            key_text = _parse_strict_quoted(raw_key)
        else:
            if any(ch in _UNQUOTED_YAML_INDICATORS or ch in {"'", '"'} for ch in raw_key):
                raise runtime_paths.RuntimeBindingError("invalid key in recall_glyph mapping")
            key_text = raw_key
        norm_key = normalize_recall_glyph_platform(key_text)
        if not norm_key:
            raise runtime_paths.RuntimeBindingError("invalid platform key in recall_glyph mapping")
        if not raw_val or raw_val.lower() in {"~", "null"}:
            continue
        if raw_val[0] in {"'", '"'}:
            val_text = _parse_strict_quoted(raw_val)
        else:
            if raw_val[0] in _UNQUOTED_YAML_INDICATORS or any(ch in "{}[]'\"" for ch in raw_val):
                raise runtime_paths.RuntimeBindingError("unsupported value syntax in recall_glyph mapping")
            val_text = raw_val
        if val_text.strip():
            result[norm_key] = val_text
    return result


def _find_unquoted_colon(text: str) -> int:
    quote: str | None = None
    idx = 0
    n = len(text)
    while idx < n:
        ch = text[idx]
        if quote == "'":
            if ch == "'":
                if idx + 1 < n and text[idx + 1] == "'":
                    idx += 2
                    continue
                quote = None
            idx += 1
            continue
        if quote == '"':
            if ch == "\\":
                idx += 2
                continue
            if ch == '"':
                quote = None
            idx += 1
            continue
        if ch in {"'", '"'}:
            quote = ch
        elif ch == ":":
            return idx
        idx += 1
    return -1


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
