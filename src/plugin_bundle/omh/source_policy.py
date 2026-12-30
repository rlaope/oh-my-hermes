"""Opt-in source restrictions at the Hermes tool-call boundary.

This is not network isolation. ``repo-first`` permits local commands and only
rejects recognizable remote access; scripts may still perform network I/O.
``local-only`` also rejects all execution tools. Neither mode confines file
paths, disables the model provider, or changes the operating system network.
An operator requiring isolation must enforce it outside this hook.
"""

from __future__ import annotations

from collections.abc import Mapping
import os
import re
import shlex
from urllib.parse import urlsplit


_LOCAL_TOOLS = frozenset({"read_file", "write_file", "patch", "search_files"})
_REMOTE_COMMANDS = frozenset({
    "curl", "wget", "http", "https", "httpie", "aria2c", "ssh", "scp",
    "sftp", "ftp", "lftp", "rsync", "nc", "ncat", "netcat", "telnet",
    "gh", "huggingface-cli", "hf",
})
_REMOTE_TEXT = re.compile(
    r"(?:https?|ftp|ssh)://|git@|"
    r"\b(?:requests|httpx|aiohttp|urllib|socket)\s*[.(]|"
    r"\b(?:fetch|urlopen|create_connection)\s*\(|"
    r"\b(?:require|import)\s*\(?\s*['\"](?:https?|net)['\"]",
    re.IGNORECASE,
)
_REMOTE_GIT = re.compile(r"\bgit\b[^\n;&|]*\b(?:clone|fetch|pull|push|ls-remote)\b")


def _permitted_docs(tool_input: object, configured: str) -> bool:
    """Check initial URLs only; the operator must trust extractor redirects."""
    hosts = {host.strip().lower() for host in configured.split(",") if host.strip()}
    if not hosts or any(not re.fullmatch(r"[a-z0-9]+(?:[.-][a-z0-9]+)*", h) for h in hosts):
        return False
    if not isinstance(tool_input, Mapping) or set(tool_input) - {"url", "urls", "char_limit"}:
        return False
    urls: list[str] = []
    for key, value in tool_input.items():
        if key == "char_limit" and type(value) is int and value >= 2000:
            continue
        if key == "url" and isinstance(value, str):
            urls.append(value)
        elif key == "urls" and isinstance(value, list) and all(isinstance(u, str) for u in value):
            urls.extend(value)
        else:
            return False
    if not urls or len(urls) > 5:
        return False
    for url in urls:
        try:
            parsed = urlsplit(url)
            if (url != url.strip() or any(ord(c) < 32 for c in url)
                    or parsed.scheme != "https" or parsed.hostname not in hosts
                    or parsed.username is not None or parsed.password is not None
                    or parsed.port not in {None, 443}):
                return False
        except ValueError:
            return False
    return True


def _block(mode: str, reason: str) -> dict[str, object]:
    return {
        "action": "block",
        "message": (
            f"OMH source policy ({mode}): {reason} "
            "Use provided local files, or ask the operator to change "
            "OMH_SOURCE_POLICY outside this run. This tool guard is not network isolation."
        ),
    }


def pre_tool_call(
    tool_name: object,
    tool_input: object,
    *,
    environ: Mapping[str, str] | None = None,
) -> dict[str, object] | None:
    """Return a block directive or None; only the operator environment selects policy.

    Missing/empty/``off`` leaves ordinary operation unchanged. Unknown configured
    values fail closed. Tool arguments cannot select or override the policy.
    Unknown tools fail closed in either restricted mode, including delegation
    and tool multiplexers whose descendants do not share this hook.
    """
    env = os.environ if environ is None else environ
    mode = env.get("OMH_SOURCE_POLICY", "").strip().lower()
    if mode in {"", "off"}:
        return None
    if mode not in {"repo-first", "local-only"}:
        return _block("invalid", "Unknown configured policy; no tool was dispatched.")
    if isinstance(tool_name, str) and tool_name in _LOCAL_TOOLS:
        return None
    if mode == "repo-first" and tool_name == "web_extract":
        if _permitted_docs(tool_input, env.get("OMH_SOURCE_DOC_HOSTS", "")):
            return None
        return _block(mode, "Extraction requires HTTPS URLs on explicit OMH_SOURCE_DOC_HOSTS.")
    if mode == "repo-first" and tool_name == "terminal":
        if not isinstance(tool_input, Mapping):
            return _block(mode, "Terminal input must contain a command string.")
        command = tool_input.get("command")
        if not isinstance(command, str) or len(command) > 65536 or not command.strip():
            return _block(mode, "Terminal input must contain a command string.")
        try:
            lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
            lexer.whitespace_split = True
            tokens = list(lexer)
        except ValueError:
            return _block(mode, "Cannot inspect malformed terminal syntax.")
        # Token inspection catches quoted executable names and absolute paths.
        remote_token = any(t.rsplit("/", 1)[-1].lower() in _REMOTE_COMMANDS for t in tokens)
        if remote_token or _REMOTE_TEXT.search(command) or _REMOTE_GIT.search(command):
            return _block(mode, "Remote retrieval or external access is not permitted.")
        return None
    return _block(mode, "This tool is not in the permitted local tool set.")
