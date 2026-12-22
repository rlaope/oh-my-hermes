from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

from ..local_store import atomic_write_text
from ..paths import expand_path

MCP_HOST_CONFIG_INSTALL_SCHEMA_VERSION = "omh_mcp_host_config_install/v1"
MCP_HOST_CONFIG_RECIPE_HOSTS = ("generic", "claude-code", "codex", "opencode", "cursor")
MCP_HOST_CONFIG_INSTALL_HOSTS = ("claude-code", "codex", "opencode", "cursor")
MCP_HOST_CONFIG_RECIPE_CLAIM_BOUNDARY = (
    "OMH MCP host config recipes are setup guidance only. They are not arbitrary shell access, "
    "connector execution, coding dispatch, implementation, verification, review, CI, merge, "
    "or proof that a specific Hermes host loaded the bridge."
)


def install_mcp_host_config(
    paths,
    *,
    host: str,
    command: str = "omh",
    config_path: str | Path | None = None,
    scope: str = "user",
    dry_run: bool = False,
    portable: bool | None = None,
    include_absolute_homes: bool | None = None,
) -> dict[str, object]:
    from .bridge import build_mcp_host_config_recipe

    normalized_command = str(command or "").strip()
    if not normalized_command:
        raise ValueError("mcp host config install requires a non-empty --command")
    normalized_scope = _normalized_scope(scope)
    if include_absolute_homes is not None and portable is not None:
        if bool(include_absolute_homes) == bool(portable):
            raise ValueError("portable and include_absolute_homes cannot conflict")
    if include_absolute_homes is not None:
        resolved_include_homes = bool(include_absolute_homes)
    elif portable is not None:
        resolved_include_homes = not bool(portable)
    else:
        resolved_include_homes = normalized_scope != "project"

    recipe = build_mcp_host_config_recipe(
        paths,
        host=host,
        command=normalized_command,
        include_absolute_homes=resolved_include_homes,
    )
    normalized_host = str(recipe["host"])
    if normalized_host == "generic":
        return _skipped_result(
            host=normalized_host,
            reason="generic host recipes are copy-paste only",
            command=normalized_command,
            config_path=config_path,
            scope=normalized_scope,
            dry_run=dry_run,
            portable=not resolved_include_homes,
        )
    if normalized_host not in MCP_HOST_CONFIG_INSTALL_HOSTS:
        return _skipped_result(
            host=normalized_host,
            reason="host is not supported by automatic config install",
            command=normalized_command,
            config_path=config_path,
            scope=normalized_scope,
            dry_run=dry_run,
            portable=not resolved_include_homes,
        )

    target_path = _target_config_path(normalized_host, config_path=config_path, scope=normalized_scope)
    args = list(recipe["server"]["args"]) if isinstance(recipe.get("server"), dict) else ["mcp", "serve"]
    tools = list(recipe["server"]["tools"]) if isinstance(recipe.get("server"), dict) else []
    before = target_path.read_text(encoding="utf-8") if target_path.exists() else ""
    if normalized_host == "codex":
        after = _ensure_codex_toml_server(before, command=normalized_command, args=args, tools=tools)
    elif normalized_host == "opencode":
        after = _ensure_json_server(
            before,
            normalized_host,
            {"type": "local", "command": [normalized_command, *args], "enabled": True},
        )
    else:
        after = _ensure_json_server(
            before,
            normalized_host,
            {"command": normalized_command, "args": args, "type": "stdio"},
        )

    changed = before != after
    if dry_run:
        status = "dry_run_would_write" if changed else "dry_run_unchanged"
    else:
        status = "updated" if changed else "unchanged"
    if changed and not dry_run:
        atomic_write_text(target_path, after)
    return {
        "schema_version": MCP_HOST_CONFIG_INSTALL_SCHEMA_VERSION,
        "host": normalized_host,
        "status": status,
        "changed": bool(changed),
        "written": bool(changed and not dry_run),
        "dry_run": bool(dry_run),
        "scope": normalized_scope,
        "portable": not resolved_include_homes,
        "path": str(target_path),
        "command": normalized_command,
        "server_args": args,
        "tools": list(recipe["server"]["tools"]) if isinstance(recipe.get("server"), dict) else [],
        "host_config_observed": bool(target_path.exists() if not dry_run else False),
        "host_runtime_observed": False,
        "host_observation_command": (
            f"{normalized_command} mcp observe-host --host {normalized_host} --session <session-id> "
            "--event host_load --status observed --evidence-ref <host-log-or-session-ref>"
        ),
        "claim_boundary": (
            "OMH wrote or planned a local MCP host config entry only. This does not prove the host loaded "
            "OMH, started the stdio server, called a tool, executed a connector, dispatched coding work, "
            "verified output, reviewed a PR, passed CI, or merged."
        ),
    }


def mcp_host_config_entry_present(host: str, path: str | Path) -> bool:
    target_path = expand_path(path)
    if not target_path.exists() or not target_path.is_file():
        return False
    try:
        config_text = target_path.read_text(encoding="utf-8")
        normalized_host = str(host or "").strip().lower()
        if normalized_host == "codex":
            return _codex_server_present(config_text)
        if normalized_host == "opencode":
            data = _read_json_config(config_text)
            mcp = data.get("mcp")
            server = mcp.get("omh") if isinstance(mcp, dict) else None
            return _json_server_present(server, command_as_list=True)
        if normalized_host in {"claude-code", "cursor"}:
            data = _read_json_config(config_text)
            mcp_servers = data.get("mcpServers")
            server = mcp_servers.get("omh") if isinstance(mcp_servers, dict) else None
            return _json_server_present(server, command_as_list=False)
    except (OSError, ValueError, RecursionError):
        # ValueError covers JSONDecodeError, TOMLDecodeError and a 5000-digit number.
        return False
    return False


def _skipped_result(
    *,
    host: str,
    reason: str,
    command: str,
    config_path: str | Path | None,
    scope: str,
    dry_run: bool,
    portable: bool = False,
) -> dict[str, object]:
    from .bridge import mcp_tool_definitions

    return {
        "schema_version": MCP_HOST_CONFIG_INSTALL_SCHEMA_VERSION,
        "host": host,
        "status": "skipped",
        "changed": False,
        "written": False,
        "dry_run": bool(dry_run),
        "scope": _normalized_scope(scope),
        "portable": bool(portable),
        "path": str(expand_path(config_path)) if config_path else "",
        "command": command,
        "server_args": ["mcp", "serve"],
        "tools": [tool["name"] for tool in mcp_tool_definitions()],
        "host_config_observed": False,
        "host_runtime_observed": False,
        "reason": reason,
        "claim_boundary": MCP_HOST_CONFIG_RECIPE_CLAIM_BOUNDARY,
    }


def _target_config_path(host: str, *, config_path: str | Path | None, scope: str) -> Path:
    if config_path:
        return expand_path(config_path)
    normalized_scope = _normalized_scope(scope)
    cwd = Path.cwd()
    home = Path.home()
    if host == "codex":
        if normalized_scope == "project":
            return (cwd / ".codex" / "config.toml").resolve()
        return expand_path(home / ".codex" / "config.toml")
    if host == "claude-code":
        if normalized_scope == "project":
            return (cwd / ".mcp.json").resolve()
        return expand_path(home / ".claude.json")
    if host == "opencode":
        if normalized_scope == "project":
            return (cwd / "opencode.json").resolve()
        return expand_path(home / ".config" / "opencode" / "opencode.json")
    if host == "cursor":
        if normalized_scope == "project":
            return (cwd / ".cursor" / "mcp.json").resolve()
        return expand_path(home / ".cursor" / "mcp.json")
    raise ValueError(f"mcp host config install host must be one of: {', '.join(MCP_HOST_CONFIG_RECIPE_HOSTS)}")


def _normalized_scope(scope: str) -> str:
    normalized = str(scope or "user").strip().lower()
    return "project" if normalized == "project" else "user"


def _ensure_json_server(config_text: str, host: str, server: dict[str, Any]) -> str:
    data = _read_json_config(config_text)
    if host == "opencode":
        mcp = data.get("mcp")
        if not isinstance(mcp, dict):
            mcp = {}
        mcp["omh"] = server
        data["mcp"] = mcp
    else:
        mcp_servers = data.get("mcpServers")
        if not isinstance(mcp_servers, dict):
            mcp_servers = {}
        mcp_servers["omh"] = server
        data["mcpServers"] = mcp_servers
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def _read_json_config(config_text: str) -> dict[str, Any]:
    stripped = config_text.strip()
    if not stripped:
        return {}
    loaded = json.loads(stripped)
    if not isinstance(loaded, dict):
        raise ValueError("MCP host config must be a JSON object")
    return loaded


def _ensure_codex_toml_server(
    config_text: str,
    *,
    command: str,
    args: list[str],
    tools: list[str] | None = None,
) -> str:
    if tools is None:
        from .bridge import mcp_tool_definitions

        tools = [tool["name"] for tool in mcp_tool_definitions()]
    block = "\n".join(
        [
            "[mcp_servers.omh]",
            f"command = {_toml_string(command)}",
            f"args = {_toml_array(args)}",
            "enabled = true",
            f"enabled_tools = {_toml_array(tools)}",
        ]
    )
    lines = config_text.splitlines()
    output: list[str] = []
    current_table: tuple[str, ...] = ()
    multiline_delim: str | None = None
    bracket_depth = 0
    skipping_table = False
    index = 0
    removed = False
    while index < len(lines):
        line = lines[index]
        if multiline_delim is None and bracket_depth == 0:
            header_path = _toml_header_path(line)
            if header_path is not None:
                current_table = header_path
                skipping_table = header_path[:2] == ("mcp_servers", "omh")
                if skipping_table:
                    removed = True
                    multiline_delim, bracket_depth = _scan_toml_line_state(line, multiline_delim, bracket_depth)
                    index += 1
                    continue
            elif skipping_table:
                multiline_delim, bracket_depth = _scan_toml_line_state(line, multiline_delim, bracket_depth)
                index += 1
                continue
            elif current_table in ((), ("mcp_servers",)):
                key_path = _toml_key_path(line)
                if key_path is not None and (current_table + key_path)[:2] == ("mcp_servers", "omh"):
                    removed = True
                    multiline_delim, bracket_depth = _scan_toml_line_state(line, multiline_delim, bracket_depth)
                    index += 1
                    while index < len(lines) and (multiline_delim is not None or bracket_depth > 0):
                        multiline_delim, bracket_depth = _scan_toml_line_state(
                            lines[index], multiline_delim, bracket_depth
                        )
                        index += 1
                    continue
        elif skipping_table:
            multiline_delim, bracket_depth = _scan_toml_line_state(line, multiline_delim, bracket_depth)
            index += 1
            continue

        output.append(line)
        multiline_delim, bracket_depth = _scan_toml_line_state(line, multiline_delim, bracket_depth)
        index += 1
    prefix = "\n".join(output).rstrip()
    separator = "\n\n" if prefix else ""
    suffix = "\n" if removed or config_text.endswith("\n") or prefix else ""
    return f"{prefix}{separator}{block}{suffix}".rstrip() + "\n"


def _codex_server_present(config_text: str) -> bool:
    data = tomllib.loads(config_text or "")
    mcp_servers = data.get("mcp_servers")
    server = mcp_servers.get("omh") if isinstance(mcp_servers, dict) else None
    return _json_server_present(server, command_as_list=False)


def _json_server_present(server: object, *, command_as_list: bool) -> bool:
    if not isinstance(server, dict):
        return False
    if command_as_list:
        command = server.get("command")
        return isinstance(command, list) and len(command) >= 3 and command[-2:] == ["mcp", "serve"]
    command = server.get("command")
    args = server.get("args")
    return isinstance(command, str) and bool(command.strip()) and isinstance(args, list) and args[-2:] == ["mcp", "serve"]


def _scan_toml_line_state(
    line: str,
    multiline_delim: str | None,
    bracket_depth: int,
) -> tuple[str | None, int]:
    index = 0
    length = len(line)
    while index < length:
        if multiline_delim is not None:
            if multiline_delim == '"""' and line[index] == "\\":
                index += 2
                continue
            if line.startswith(multiline_delim, index):
                quote = multiline_delim[0]
                end = index + 3
                # TOML allows up to two extra quotes immediately before closing """ / '''.
                while end < length and end - index < 5 and line[end] == quote:
                    end += 1
                multiline_delim = None
                index = end
                continue
            index += 1
            continue

        ch = line[index]
        if ch == "#":
            break
        if line.startswith('"""', index):
            multiline_delim = '"""'
            index += 3
            continue
        if line.startswith("'''", index):
            multiline_delim = "'''"
            index += 3
            continue
        if ch == '"':
            index += 1
            while index < length:
                if line[index] == "\\":
                    index += 2
                    continue
                if line[index] == '"':
                    index += 1
                    break
                index += 1
            continue
        if ch == "'":
            index += 1
            while index < length:
                if line[index] == "'":
                    index += 1
                    break
                index += 1
            continue
        if ch in "[{":
            bracket_depth += 1
        elif ch in "]}":
            bracket_depth = max(0, bracket_depth - 1)
        index += 1
    return multiline_delim, bracket_depth


def _toml_key_lhs(line: str) -> str | None:
    index = 0
    length = len(line)
    while index < length:
        ch = line[index]
        if ch == "#":
            return None
        if ch == "=":
            return line[:index]
        if ch in "[{":
            return None
        if ch == '"':
            index += 1
            while index < length:
                if line[index] == "\\":
                    index += 2
                    continue
                if line[index] == '"':
                    index += 1
                    break
                index += 1
            continue
        if ch == "'":
            index += 1
            while index < length:
                if line[index] == "'":
                    index += 1
                    break
                index += 1
            continue
        index += 1
    return None


def _toml_key_path(line: str) -> tuple[str, ...] | None:
    lhs = _toml_key_lhs(line)
    if lhs is None or not lhs.strip():
        return None
    try:
        parsed = tomllib.loads(f"{lhs} = 0\n")
    except tomllib.TOMLDecodeError:
        return None
    segments: list[str] = []
    current: object = parsed
    while isinstance(current, dict) and len(current) == 1:
        key, value = next(iter(current.items()))
        segments.append(key)
        current = value
    if not segments or current != 0:
        return None
    return tuple(segments)


def _toml_header_path(line: str) -> tuple[str, ...] | None:
    stripped = line.strip()
    if not stripped.startswith("["):
        return None
    try:
        parsed = tomllib.loads(f"{line}\n")
    except tomllib.TOMLDecodeError:
        return None
    segments: list[str] = []
    current: object = parsed
    while isinstance(current, dict) and len(current) == 1:
        key, value = next(iter(current.items()))
        segments.append(key)
        if isinstance(value, list):
            if len(value) == 1 and isinstance(value[0], dict):
                current = value[0]
            else:
                return None
        else:
            current = value
    if not segments or current != {}:
        return None
    return tuple(segments)


def _toml_string(value: str) -> str:
    return json.dumps(value)


def _toml_array(values: list[str]) -> str:
    return "[" + ", ".join(_toml_string(value) for value in values) + "]"
