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
import time
from typing import Any

from ..mcp.bridge import build_mcp_manifest
from ..paths import OmhPaths
from ..version import __version__
from .antigravity_usage import Stats
from .gateway import Event
from .gateway_contract import REASONING_LEVELS
from .markdown import clean_text
from .transcript import NOTICE_INFO, NOTICE_WARN, AssistantBlock, NoticeBlock, Transcript

Frame = dict[str, Any]
PROMPT = "session/prompt"
CONFIGURE = "session/set_config_option"
LIST = "session/list"
MODES = ("default", "accept-edits", "auto", "plan")
MAX_PERMISSION = 1024 * 1024  # complete escaped structured call, including repeated edit fields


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


def nearest_effort(want: str, choices: dict[str, str]) -> str:
    """Match only known levels, preserving the agent's original option ID. Prefer lower on ties."""
    want = want.lower()
    if want not in REASONING_LEVELS:
        return ""
    rank = REASONING_LEVELS.index(want)
    offered = {value.lower(): value for value in choices}
    candidates = [(abs(index - rank), index, offered[level]) for index, level in enumerate(REASONING_LEVELS)
                  if level in offered and (level != "none" or want == "none")]
    return min(candidates)[2] if candidates else ""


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
    def read(cls, request_id: int | str, params: Frame) -> Permission:
        call = params.get("toolCall")
        if not isinstance(call, dict) or not _text(call.get("toolCallId")):
            raise ValueError("missing tool identity")
        # ACP ToolCallUpdate can omit title. A named call with its actual arguments is still reviewable.
        if not any(_text(call.get(key)).strip() for key in ("title", "name")):
            raise ValueError("missing action name")
        # An explicit {} is the complete invocation for a no-argument MCP tool.
        if not (isinstance(call.get("rawInput"), dict) or isinstance(call.get("args"), dict)
                or any(call.get(key) for key in ("rawInput", "args", "content"))):
            raise ValueError("missing tool input; request a complete action")
        options = _records(params.get("options"))
        ids = [_text(row.get("optionId")) for row in options]
        if not all(ids) or len(ids) != len(set(ids)) or options != params.get("options"):
            raise ValueError("invalid permission options")
        once = {}
        for row in options:
            kind = row.get("kind")
            if kind in ("allow_once", "reject_once"):
                if kind in once:
                    raise ValueError("ambiguous one-time options")
                once[kind] = row["optionId"]
        if not once:
            raise ValueError("agy offered no one-time decision; no permanent rule was saved")
        # A write can contain the same document in args, rawInput and a diff. Bound the complete
        # escaped representation, not a truncated preview. Keep the smaller cap for opaque input.
        limit = 64 * 1024 if any(isinstance(call.get(k), str) for k in ("args", "rawInput")) else MAX_PERMISSION
        for indent in (2, None):
            parts = []
            size = 0
            encoder = json.JSONEncoder(ensure_ascii=True, indent=indent, separators=(",", ": " if indent else ":"))
            for part in encoder.iterencode(call):
                size += len(part)
                if size > limit:
                    break
                parts.append(part)
            else:
                return cls(request_id, "".join(parts), once.get("allow_once", ""), once.get("reject_once", ""))
        raise ValueError("too large to review in full; ask for smaller edits")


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
        self.stats = Stats()
        self.supports_images = False
        self.supports_list = False
        self.on_list: Callable[[list[tuple[str, str]], str], None] | None = None
        self.commands: list[str] = []
        self.plan: list[str] = []
        self.choices: dict[str, dict[str, str]] = {}
        self.selected: dict[str, str] = {}
        self.inherit_effort = ""
        self.config_deadline = 0.0
        self.config_label = ""
        self._tools: dict[str, str] = {}
        self.copy_reply: AssistantBlock | None = None
        self.on_complete: Callable[[Transcript], None] | None = None
        self.on_settled: Callable[[str, bool], None] | None = None

    def _request(self, method: str, **params: Any) -> None:
        self.sequence += 1
        self.pending = method
        self.send({"jsonrpc": "2.0", "id": self.sequence, "method": method, "params": params})

    def start(self) -> None:
        self._request("initialize", protocolVersion=1, clientCapabilities={},
                      clientInfo={"name": "omh", "version": __version__})

    def feedback(self, text: str, level: str = NOTICE_INFO) -> None:
        """Local feedback during a turn must not end a streaming reply or running tool."""
        self.transcript.add_aside(NoticeBlock(text, level))

    def submit(self, text: str, *, outgoing: str | None = None, images: tuple[Frame, ...] = ()) -> None:
        if self.pending or not self.session_id or not text.strip():
            return
        if images and not self.supports_images:
            raise AgentError("This agent does not advertise image prompts.")
        self.inherit_effort = ""  # no unsolicited change from a late settings update mid-chat
        self.transcript.add_user(text)
        self._event("message.start")
        self.stats.start()
        self._request(PROMPT, sessionId=self.session_id, prompt=[{"type": "text", "text": outgoing or text}, *images])

    def configure(self, key: str, value: str, *, reviewed: bool = False) -> bool:
        if key == "mode" and (not reviewed or value not in MODES or self.permission is not None):
            return False
        if self.pending or not self.session_id or value not in self.choices.get(key, {}):
            return False
        self.inherit_effort = ""
        self.config_label = "effort" if key == "thought_level" else key
        self.config_deadline = time.monotonic() + 10
        self._request(CONFIGURE, sessionId=self.session_id, configId=key, value=value)
        return True

    def list_sessions(self, cursor: str = "") -> None:
        if self.pending or not self.session_id or not self.supports_list:
            self.transcript.add_notice("No session browser available. Use /session for the resume command.")
            return
        self.config_deadline = time.monotonic() + 10
        self.config_label = "session list"
        self._request(LIST, cwd=self.transcript.cwd, **({"cursor": cursor} if cursor else {}))

    def _listed(self, result: Frame) -> None:
        choices = {}
        for row in _records(result.get("sessions")):
            sid = row.get("sessionId")
            if row.get("cwd") != self.transcript.cwd or not valid_session_id(sid):
                continue
            title = clean_text(_text(row.get("title"))[:160])
            choices[sid] = f"{title} · {sid}" if title else sid
            if len(choices) >= 512:
                break
        cursor = _text(result.get("nextCursor"))
        if self.on_list:
            self.on_list([(label, sid) for sid, label in choices.items()], cursor if len(cursor) <= 4096 else "")

    def expire_config(self) -> bool:
        if self.pending not in (CONFIGURE, LIST) or time.monotonic() < self.config_deadline:
            return False
        self.pending = ""  # receive ignores late replies by request ID
        self.transcript.add_notice(f"No confirmation from agy for {self.config_label}. Check /status.", NOTICE_WARN)
        return True

    def cancel(self) -> None:
        if self.pending == LIST:
            self.pending = ""  # ignore late list replies; there's no active prompt to stop
            return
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
                    try:
                        if len(self._waiting) >= 8:
                            raise ValueError("too many requests; ask for one action at a time")
                        ask = Permission.read(request_id, params)
                    except RecursionError:
                        self.feedback("Permission cancelled: input too deeply nested.", NOTICE_WARN)
                    except ValueError as reason:
                        self.feedback(f"Permission cancelled: {reason}.", NOTICE_WARN)
                    else:
                        if self.permission:
                            self._waiting.append(ask)
                        else:
                            self.permission = ask
                        return
                self._reply(request_id)
            else:
                self.send({"jsonrpc": "2.0", "id": request_id,
                           "error": {"code": -32601, "message": "Method not supported"}})
            return
        if type(request_id) is not int or request_id != self.sequence or not self.pending:
            return  # stale reply; in particular, never end a different turn
        method, self.pending = self.pending, ""
        stopped = self.stopping
        unanswered = self.permission is not None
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
                self.stats.finish({}, stopped)
                self.transcript.fail_turn(message)
                if self.on_settled:
                    self.on_settled("error", stopped)
            elif method == CONFIGURE:
                self.transcript.add_notice(f"Antigravity refused the {self.config_label} change{reason}.", NOTICE_WARN)
            elif method == LIST:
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
            caps = result.get("agentCapabilities")
            prompts = caps.get("promptCapabilities") if isinstance(caps, dict) else None
            self.supports_images = isinstance(prompts, dict) and prompts.get("image") is True
            sessions = caps.get("sessionCapabilities") if isinstance(caps, dict) else None
            self.supports_list = (isinstance(sessions, dict) and isinstance(sessions.get("list"), dict)
                                  and caps.get("loadSession") is True)
            if self.resume:
                if not isinstance(caps, dict) or not caps.get("loadSession"):
                    raise AgentError("This agy does not support session/load. No new session was opened.")
                self._request("session/load", sessionId=self.resume, **params)
            else:
                self._request("session/new", **params)
        elif method == LIST:
            self._listed(result)
        elif method == PROMPT:
            # A terminal response overtaking a live approval is not a completed turn.
            # Apply the same decision to the checkpoint, statistics and queue.
            if unanswered:
                result = {**result, "stopReason": "unanswered"}
            self.stats.finish(result, stopped)
            reason = result.get("stopReason")
            self._finish_reply(interrupted=stopped or reason != "end_turn")
            if reason == "end_turn" and not stopped and self.on_complete:
                self.on_complete(self.transcript)
            if reason not in ("end_turn", "cancelled"):
                self.transcript.add_notice(f"Antigravity stopped: {clean_text(_text(reason)) or 'unknown reason'}.", NOTICE_WARN)
            if self.on_settled:
                self.on_settled(_text(reason), stopped)
        else:
            if method != CONFIGURE:
                sid = result.get("sessionId", self.resume)
                if not valid_session_id(sid) or (self.resume and self.resume != sid):
                    raise AgentError("Antigravity returned an invalid or different session id.")
                self.session_id = sid
                if method == "session/load":
                    # Load streams history before its response, not as part of our first turn.
                    self._finish_reply()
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
                if key not in ("model", "thought_level", "mode") or row.get("type") != "select":
                    continue
                if key == "mode" and (row.get("category") != "mode" or row.get("currentValue") not in MODES):
                    continue
                self.selected[key] = _text(row.get("currentValue"))
                self.choices[key] = {entry["value"]: clean_text(_text(entry.get("name")) or entry["value"])
                                     for entry in _records(row.get("options")) if _text(entry.get("value"))
                                     and (key != "mode" or entry["value"] in MODES)}
            current = self.selected.get("model", "")
            self.model = self.choices.get("model", {}).get(current, clean_text(current)) or self.model
        self.transcript.model = self.model
        # A load can stream settings before the session ID is confirmed. Wait for both.
        levels = self.choices.get("thought_level")
        if self.inherit_effort and self.session_id and levels and not self.pending:
            want, self.inherit_effort = self.inherit_effort, ""
            target = nearest_effort(want, levels)
            if target and target != self.selected.get("thought_level"):
                self.configure("thought_level", target)

    def _event(self, kind: str, **payload: Any) -> None:
        self.transcript.apply(Event(kind, self.session_id, payload))

    def _finish_reply(self, *, interrupted: bool = False) -> None:
        """Keep sealed history for /copy without treating replay as a live turn."""
        self._event("message.complete", status="interrupted" if interrupted else "complete")
        if reply := self.transcript.last_completed_assistant:
            self.copy_reply = reply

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
            if kind == "plan":
                self.plan = []
                for entry in _records(update.get("entries"))[:128]:
                    status = _text(entry.get("status"))
                    if status in ("pending", "in_progress", "completed") and (text := _text(entry.get("content"))):
                        label = clean_text(" ".join(text[:1000].split())) + ("…" if len(text) > 1000 else "")
                        self.plan.append(f"[{status.replace('_', ' ')}] {label}")
            elif kind in ("agent_message_chunk", "user_message_chunk") and isinstance(content, dict):
                if content.get("type") == "text" and (text := _text(content.get("text"))):
                    if kind == "agent_message_chunk":
                        self._event("message.delta", text=text)
                    elif self.pending == "session/load":
                        if self.transcript.blocks and isinstance(self.transcript.blocks[-1], AssistantBlock):
                            self._finish_reply()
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
