"""One user-driven ACP session. agy owns history, models, tools and execution.

No model API, transcript replay, credential lookup, or gateway requests. Event
objects below are *local* input to the same renderer as an ordinary OMH chat.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
import os
import re
import sys
from typing import Any

from ..mcp.bridge import build_mcp_manifest
from ..paths import OmhPaths
from ..version import __version__
from .gateway import Event
from .markdown import clean_text
from .transcript import NOTICE_WARN, Transcript

Frame = dict[str, Any]
PROMPT = "session/prompt"
CONFIGURE = "session/set_config_option"
MAX_PERMISSION = 64 * 1024  # decline instead of truncating a large edit on the approval screen


class AgentError(RuntimeError):
    """Public diagnostic. Do not forward the child's stderr or arbitrary RPC error data."""


def require_isolated_agent(result: Frame) -> str:
    """The file-storage switch is undocumented. Check both the disposable and the actual agent."""
    info = result.get("agentInfo")
    if not isinstance(info, dict) or info.get("name") != "Antigravity ACP Server":
        raise AgentError("Account isolation requires the Antigravity ACP Server.")
    version = info.get("version")
    if version not in ("1.6.5", "1.6.6", "1.6.7"):
        raise AgentError("Account isolation is only verified for Linux agy 1.6.5, 1.6.6 and 1.6.7.")
    return version


def valid_session_id(value: object) -> bool:
    # IDs are also printed on the exit card as a shell argument.
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}", value) is not None


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _records(value: object) -> list[Frame]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _bridge(paths: OmhPaths) -> Frame:
    # Use this exact installation, not an `omh` the workspace might put on PATH.
    spec = build_mcp_manifest(paths, command=sys.executable)["server"]
    return {"name": "omh", "command": spec["command"], "env": [],
            "args": ["-I", "-P", "-m", "omh.cli", *spec["args"]]}


@dataclass(frozen=True)
class Permission:
    request_id: int | str
    detail: str
    allow: str
    deny: str

    @classmethod
    def read(cls, request_id: int | str, params: Frame) -> Permission | None:
        call = params.get("toolCall")
        if not isinstance(call, dict) or not _text(call.get("toolCallId")) or not _text(call.get("title")).strip():
            return None
        # An explicit {} is the complete invocation for a no-argument MCP tool.
        if not (isinstance(call.get("rawInput"), dict) or isinstance(call.get("args"), dict)
                or any(call.get(key) for key in ("rawInput", "args", "content"))):
            return None
        options = _records(params.get("options"))
        ids = [_text(row.get("optionId")) for row in options]
        if not all(ids) or len(ids) != len(set(ids)):
            return None
        once = {}
        for row in options:
            kind = row.get("kind")
            if kind in ("allow_once", "reject_once"):
                if kind in once:
                    return None
                once[kind] = row["optionId"]
        if not once:
            return None
        # Show the actual input, including edits, not just the agent's summary. Escapes (including
        # newlines, bidi and terminal controls) must be visible. Never offer persistent grants.
        # Bound the indented representation too: indentation can dwarf the original wire size.
        parts = []
        size = 0
        try:
            for part in json.JSONEncoder(ensure_ascii=True, indent=2).iterencode(call):
                size += len(part)
                if size > MAX_PERMISSION:
                    return None
                parts.append(part)
        except RecursionError:
            return None
        detail = "".join(parts)
        return cls(request_id, detail, once.get("allow_once", ""), once.get("reject_once", ""))


class Session:
    def __init__(self, send: Callable[[Frame], None], paths: OmhPaths, resume: str | None, tools: bool,
                 *, named_account: str | None = None, checked_version: str | None = None) -> None:
        self.send = send
        self.named_account = named_account
        self.checked_version = checked_version
        self.resume = resume
        self.servers = [_bridge(paths)] if tools else []
        self.transcript = Transcript()
        self.transcript.agent_name = "Antigravity"
        self.transcript.cwd = os.getcwd()
        self.session_id = ""
        self.pending = ""
        self.sequence = 0
        self.stopping = False
        self.permission: Permission | None = None
        self._waiting: list[Permission] = []
        self.model = ""
        self.usage = ""
        self.commands: list[str] = []
        self.choices: dict[str, dict[str, str]] = {}
        self.selected: dict[str, str] = {}
        self._tools: dict[str, str] = {}
        self.on_complete: Callable[[Transcript], None] | None = None

    def _request(self, method: str, **params: Any) -> None:
        self.sequence += 1
        self.pending = method
        self.send({"jsonrpc": "2.0", "id": self.sequence, "method": method, "params": params})

    def start(self) -> None:
        self._request("initialize", protocolVersion=1, clientCapabilities={},
                      clientInfo={"name": "omh", "version": __version__})

    def submit(self, text: str, *, outgoing: str | None = None) -> None:
        if self.pending or not self.session_id or not text.strip():
            return
        self.transcript.add_user(text)
        self._event("message.start")
        self._request(PROMPT, sessionId=self.session_id, prompt=[{"type": "text", "text": outgoing or text}])

    def configure(self, key: str, value: str) -> bool:
        if self.pending or not self.session_id or value not in self.choices.get(key, {}):
            return False
        self._request(CONFIGURE, sessionId=self.session_id, configId=key, value=value)
        return True

    def cancel(self) -> None:
        if self.pending != PROMPT or self.stopping:
            return
        self.stopping = True
        while self.permission:
            self.answer(None)
        self.send({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": self.session_id}})

    def _reply(self, request_id: str | int, option: str = "") -> None:
        outcome = {"outcome": "selected", "optionId": option} if option else {"outcome": "cancelled"}
        self.send({"jsonrpc": "2.0", "id": request_id, "result": {"outcome": outcome}})

    def answer(self, allow: bool | None) -> None:
        ask = self.permission
        if ask:
            self.permission = self._waiting.pop(0) if self._waiting else None
            self._reply(ask.request_id, "" if allow is None else ask.allow if allow else ask.deny)

    def receive(self, frame: Frame) -> None:
        if frame.get("jsonrpc") != "2.0":
            raise AgentError("Expected an ACP 1.0 agent. Check `agy acp --help`.")
        request_id = frame.get("id")
        if "method" in frame:
            params = frame.get("params")
            if not isinstance(params, dict):
                params = {}
            bound = self.session_id or (self.resume if self.pending == "session/load" else None)
            here = bool(bound) and params.get("sessionId") == bound
            if request_id is None:
                update = params.get("update")
                if here and frame["method"] == "session/update" and isinstance(update, dict):
                    self._update(update)
            elif frame["method"] == "session/request_permission":
                if here and self.pending == PROMPT and not self.stopping:
                    if any(ask and ask.request_id == request_id for ask in (self.permission, *self._waiting)):
                        return  # never answer the same live request twice
                    ask = Permission.read(request_id, params)
                    if ask and len(self._waiting) < 8:
                        if self.permission:
                            self._waiting.append(ask)
                        else:
                            self.permission = ask
                        return
                    self.transcript.add_notice("Declined a permission request that could not be shown safely.", NOTICE_WARN)
                self._reply(request_id)
            else:
                self.send({"jsonrpc": "2.0", "id": request_id,
                           "error": {"code": -32601, "message": "Method not supported"}})
            return
        if type(request_id) is not int or request_id != self.sequence or not self.pending:
            return  # stale reply; in particular, never end a different turn
        method, self.pending = self.pending, ""
        stopped = self.stopping
        self.permission = None
        self._waiting.clear()
        self.stopping = False
        self._tools.clear()
        if "error" in frame:
            error = frame["error"]
            code = error.get("code") if isinstance(error, dict) else None
            if code == -32000:
                if self.named_account:
                    raise AgentError(f"Antigravity needs sign-in for {self.named_account}. Reopen that account and "
                                     "press O to sign out, then L to sign in.")
                raise AgentError("Antigravity needs sign-in. Run `agy login` in a terminal, then try again.")
            reason = f" (ACP {code})" if type(code) is int else ""
            if method == "session/load":
                raise AgentError(f"agy could not reopen chat {self.resume}{reason}. It may have been deleted. "
                                 "Press F on the opening screen to start a new chat instead.")
            message = f"Antigravity refused {method}{reason}."
            if method == PROMPT:
                self.transcript.fail_turn(message)
            elif method == CONFIGURE:
                self.transcript.add_notice(message, NOTICE_WARN)
            else:
                raise AgentError(message)
            return
        result = frame.get("result")
        if not isinstance(result, dict):
            raise AgentError("Incomplete response from agy.")
        if method == "initialize":
            if result.get("protocolVersion") != 1:
                raise AgentError("This terminal requires ACP protocol version 1.")
            if self.named_account and require_isolated_agent(result) != self.checked_version:
                raise AgentError("The agy version changed after the isolation check. No chat opened.")
            params = {"cwd": self.transcript.cwd, "mcpServers": self.servers}
            if self.resume:
                caps = result.get("agentCapabilities")
                if not isinstance(caps, dict) or not caps.get("loadSession"):
                    raise AgentError("This agy does not support session/load. No new session was opened.")
                self._request("session/load", sessionId=self.resume, **params)
            else:
                self._request("session/new", **params)
        elif method == PROMPT:
            reason = result.get("stopReason")
            self._event("message.complete", status="interrupted" if reason == "cancelled" else "complete")
            if reason == "end_turn" and not stopped and self.on_complete:
                self.on_complete(self.transcript)
            if reason not in ("end_turn", "cancelled"):
                self.transcript.add_notice(f"Antigravity stopped: {clean_text(_text(reason)) or 'unknown reason'}.", NOTICE_WARN)
        else:
            if method != CONFIGURE:
                sid = result.get("sessionId", self.resume)
                if not valid_session_id(sid) or (self.resume and self.resume != sid):
                    raise AgentError("Antigravity returned an invalid or different session id.")
                self.session_id = sid
                if method == "session/load":
                    # Load streams history before its response, not as part of our first turn.
                    self._event("message.complete")
                models = result.get("models")
                if isinstance(models, dict):
                    self.model = clean_text(_text(models.get("currentModelId")))
            self._settings(result)

    def _settings(self, data: Frame) -> None:
        if isinstance(data.get("configOptions"), list):
            self.choices.clear()
            self.selected.clear()
            for row in _records(data["configOptions"]):
                key = row.get("id")
                if key not in ("model", "thought_level") or row.get("type") != "select":
                    continue
                self.selected[key] = _text(row.get("currentValue"))
                self.choices[key] = {entry["value"]: clean_text(_text(entry.get("name")) or entry["value"])
                                     for entry in _records(row.get("options")) if _text(entry.get("value"))}
            current = self.selected.get("model", "")
            self.model = self.choices.get("model", {}).get(current, clean_text(current)) or self.model
        self.transcript.model = self.model

    def _event(self, kind: str, **payload: Any) -> None:
        self.transcript.apply(Event(kind, self.session_id, payload))

    def _update(self, update: Frame) -> None:
        kind = update.get("sessionUpdate")
        if kind == "config_option_update":
            self._settings(update)
        elif kind == "available_commands_update":
            self.commands = [clean_text(_text(row.get("name"))) for row in _records(update.get("availableCommands"))]
        elif kind == "usage_update":
            used, size = update.get("used"), update.get("size")
            if type(used) is int and type(size) is int:
                self.usage = f"{used:,}/{size:,} ctx"
        elif self.pending in (PROMPT, "session/load"):
            content = update.get("content")
            if kind in ("agent_message_chunk", "user_message_chunk") and isinstance(content, dict):
                if content.get("type") == "text" and (text := _text(content.get("text"))):
                    if kind == "agent_message_chunk":
                        self._event("message.delta", text=text)
                    elif self.pending == "session/load":
                        self.transcript.add_user(text, recorded=True)
            elif kind in ("tool_call", "tool_call_update"):
                tool_id = _text(update.get("toolCallId"))
                if not tool_id:
                    return
                name = _text(update.get("name")) or _text(update.get("kind")) or "tool"
                if tool_id not in self._tools:
                    self._tools[tool_id] = name
                    self._event("tool.start", tool_id=tool_id, name=name, context=_text(update.get("title")))
                status = update.get("status")
                if status in ("completed", "failed"):
                    self._event("tool.complete", tool_id=tool_id, name=self._tools.pop(tool_id),
                                result={"success": status == "completed"})
