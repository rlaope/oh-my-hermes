"""One user-driven ACP session. agy owns history, models, tools and execution.

No model API, transcript replay, credential lookup, or gateway requests. Event
objects below are *local* input to the same renderer as an ordinary OMH chat.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import islice
import json
import os
import re
import sys
import time
from typing import Any

from ..mcp.bridge import build_mcp_manifest
from ..paths import OmhPaths
from ..version import __version__
from .antigravity_events import ToolActivity, ToolDetail, display_text
from .antigravity_protocol import advertised_extensions, auto_review, command_catalog, limit_hint, native_meta, service_tier
from .antigravity_usage import Stats
from .gateway import Event
from .gateway_contract import REASONING_LEVELS
from .markdown import clean_text
from .transcript import (
    NOTICE_INFO, NOTICE_WARN, STEER_REFUSED, STEER_TAKEN, AssistantBlock, NoticeBlock, SteerBlock, Transcript,
)

Frame = dict[str, Any]
PROMPT = "session/prompt"
USAGE = "/usage"  # local pending state, not an ACP method or a conversation turn
_USAGE_LIMIT = 16 * 1024
_POINT_LIMIT = 256
_ACTIVITY_LIMIT = 128
_EVICTED_LIMIT = 4096
CONFIGURE = "session/set_config_option"
LIST = "session/list"
LOAD = "session/load"
RESUME = "session/resume"
FORK = "session/fork"
MODES = ("default", "accept-edits", "auto", "plan")
MAX_PERMISSION = 1024 * 1024  # complete escaped structured call, including repeated edit fields


class AgentError(RuntimeError):
    """Public diagnostic. Do not forward the child's stderr or arbitrary RPC error data."""


class NotQueued(AgentError):
    """The local writer rejected this frame before it could reach the child."""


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


def _object(value: object) -> Frame:
    return value if isinstance(value, dict) else {}


def _agy_version(result: Frame) -> tuple[int, int]:
    """Only release builds of Google's v1 server get version-specific extensions."""
    info = _object(result.get("agentInfo"))
    if info.get("name") == "Antigravity ACP Server":
        match = re.fullmatch(r"1\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})", _text(info.get("version")))
        if match:
            return int(match[1]), int(match[2])
    return 0, 0


def _message_id(value: object) -> bool:
    return re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,255}", _text(value)) is not None


def _opaque_id(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 256 and value.isprintable() and value.strip() == value


def _media(block: Frame, kind: str) -> bool:
    return (block.get("type") == kind and _text(block.get("mimeType")).startswith(kind + "/")
            and bool(_text(block.get("data"))))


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
    review: str = ""

    @classmethod
    def read(cls, request_id: int | str, params: Frame) -> Permission:
        call = params.get("toolCall")
        if not isinstance(call, dict) or not _opaque_id(call.get("toolCallId")):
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
        if not all(map(_opaque_id, ids)) or len(ids) != len(set(ids)) or options != params.get("options"):
            raise ValueError("invalid permission options")
        once = {}
        for row in options:
            kind = row.get("kind")
            if kind in ("allow_once", "reject_once"):
                if kind in once:
                    raise ValueError("ambiguous one-time options")
                once[kind] = row["optionId"]
            elif kind not in ("allow_always", "reject_always"):
                raise ValueError("unknown permission option")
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
                # Count the entire original against the review limit. Omit only the protocol extension
                # envelope from display; never filter any field inside args, rawInput or the edit itself.
                if "_meta" in call:
                    parts = encoder.iterencode({k: v for k, v in call.items() if k != "_meta"})
                return cls(request_id, "".join(parts), once.get("allow_once", ""), once.get("reject_once", ""),
                           auto_review(params, call))
        raise ValueError("too large to review in full; ask for smaller edits")


@dataclass
class _Turn:
    """The original owns its reply and usage. The queue also needs every steer confirmed."""
    request_id: int
    response: Frame | None = None
    question_id: int | str | None = None
    steered: bool = False
    steer_refused: bool = False
    steering: dict[int, SteerBlock] = field(default_factory=dict)

    def receive(self, frame: Frame, transcript: Transcript) -> None:
        request_id = frame["id"]
        if request_id == self.request_id and self.response is None:
            self.response = frame
        elif block := self.steering.pop(request_id, None):
            result = frame.get("result")
            if isinstance(result, dict) and result.get("stopReason", "end_turn") == "end_turn":
                transcript.steer_answered(block, STEER_TAKEN)
            else:
                self.steer_refused = True
                transcript.steer_answered(block, STEER_REFUSED, "Guidance not confirmed; not retried")


class Session:
    def __init__(self, send: Callable[[Frame], None], paths: OmhPaths, resume: str | None, tools: bool,
                 *, named_account: str | None = None, checked_version: str | None = None) -> None:
        self.send = send
        self.named_account = named_account
        self.checked_version = checked_version
        self.resume = resume
        self.fast_resume = False
        self.fork_from = ""
        self.fork_point = ""
        self.extra_dirs: tuple[str, ...] = ()
        self._source = ""
        self._closed = False
        self.servers = [_bridge(paths)] if tools else []
        self.transcript = Transcript()
        self.transcript.agent_name = "Antigravity"
        self.transcript.cwd = os.getcwd()
        self.session_id = ""
        self.title = ""
        self.fork_points: list[tuple[str, str]] = []
        self._previews: dict[str, str] = {}
        self.pending = ""
        self.sequence = 0
        self._turn: _Turn | None = None
        self.stopping = False
        self.permission: Permission | None = None
        self._waiting: list[Permission] = []
        self.model = ""
        self.usage = ""
        self._usage_text = ""
        self._usage_compatible = False
        self.supports_usage = False
        self.stats = Stats()
        self._agent_version = ""
        self._extensions: tuple[str, ...] = ()
        self.tier = ""
        self.supports_images = False
        self.supports_steer = False
        self.supports_audio = False
        self.supports_embedded = False
        self.supports_dirs = False
        self.supports_load = False
        self.supports_resume = False
        self.supports_fork = False
        self.supports_fork_point = False
        self.supports_close = False
        self.supports_list = False
        self.supports_resume_list = False
        self.on_list: Callable[[list[tuple[str, str]], str], None] | None = None
        self.on_question: Callable[[int | str, Frame], bool] | None = None
        self.on_question_end: Callable[[], bool | None] | None = None
        self._forms = False
        self.commands: list[str] = []
        self.command_hints: dict[str, str] = {}
        self.plan: list[str] = []
        self.choices: dict[str, dict[str, str]] = {}
        self.selected: dict[str, str] = {}
        self.inherit_effort = ""
        self.config_deadline = 0.0
        self.config_label = ""
        self._tools: dict[str, ToolDetail] = {}
        self._activity: dict[str, ToolActivity] = {}
        self._evicted: set[str] = set()
        self.copy_reply: AssistantBlock | None = None
        self.on_complete: Callable[[Transcript], None] | None = None
        self.on_settled: Callable[[str, bool], None] | None = None

    def _frame(self, method: str, **params: Any) -> Frame:
        return {"jsonrpc": "2.0", "id": self.sequence + 1, "method": method, "params": params}

    def _request(self, method: str, **params: Any) -> None:
        frame = self._frame(PROMPT if method == USAGE else method, **params)
        self.sequence, self.pending = frame["id"], method
        self.send(frame)

    def start(self) -> None:
        if self.sequence or self.session_id or self._closed:
            raise AgentError("Already connected. Open a new connection to change chats.")
        self._forms = self.on_question is not None
        client = {"elicitation": {"form": {}}} if self._forms else {}
        self._request("initialize", protocolVersion=1, clientCapabilities=client,
                      clientInfo={"name": "omh", "version": __version__})

    def _open(self, result: Frame) -> None:
        if type(result.get("protocolVersion")) is not int or result["protocolVersion"] != 1:
            raise AgentError("This terminal requires ACP protocol version 1.")
        if self.named_account and require_isolated_agent(result) != self.checked_version:
            raise AgentError("The agy version changed after the isolation check. No chat opened.")
        caps = _object(result.get("agentCapabilities"))
        prompts = _object(caps.get("promptCapabilities"))
        sessions = _object(caps.get("sessionCapabilities"))
        self.supports_images = prompts.get("image") is True
        self.supports_audio = prompts.get("audio") is True
        self.supports_embedded = prompts.get("embeddedContext") is True
        self.supports_dirs = isinstance(sessions.get("additionalDirectories"), dict)
        self.supports_load = caps.get("loadSession") is True
        self.supports_resume = isinstance(sessions.get("resume"), dict)
        self.supports_close = isinstance(sessions.get("close"), dict)
        self.supports_fork = isinstance(sessions.get("fork"), dict)
        version = _agy_version(result)
        if version != (0, 0):
            self._agent_version = result["agentInfo"]["version"]
        self._extensions = advertised_extensions(caps)
        self.supports_steer = version >= (5, 0)
        self._usage_compatible = version >= (5, 31)
        self.supports_fork_point = self.supports_fork and version >= (5, 28)
        can_list = isinstance(sessions.get("list"), dict)
        self.supports_list = can_list and self.supports_load
        self.supports_resume_list = self.supports_list or (can_list and self.supports_resume)

        params: Frame = {"cwd": self.transcript.cwd, "mcpServers": self.servers}
        if not isinstance(self.extra_dirs, tuple) or len(self.extra_dirs) > 16:
            raise AgentError("Expected up to 16 additional directories.")
        if self.extra_dirs:
            if not self.supports_dirs:
                raise AgentError("This agy does not support additional directories. No chat opened.")
            seen = {os.path.normcase(self.transcript.cwd)}
            for path in self.extra_dirs:
                if (not isinstance(path, str) or not path.isprintable() or len(path) > 4096
                        or not os.path.isabs(path) or os.path.realpath(path) != path or not os.path.isdir(path)
                        or os.path.normcase(path) in seen):
                    raise AgentError("Invalid or duplicate additional directory. No chat opened.")
                seen.add(os.path.normcase(path))
            params["additionalDirectories"] = list(self.extra_dirs)

        if self.resume is not None and not valid_session_id(self.resume):
            raise AgentError("Invalid Antigravity session id.")
        if self.fork_from != "" or self.fork_point != "":
            if not valid_session_id(self.fork_from) or (self.resume and self.resume != self.fork_from):
                raise AgentError("Invalid or conflicting source for session/fork.")
            if not self.supports_fork:
                raise AgentError("This agy does not support session/fork. No chat opened.")
            if self.fork_point != "":
                if not self.supports_fork_point or not _message_id(self.fork_point):
                    raise AgentError("Invalid or unsupported fork point. No chat opened.")
                params["_meta"] = {"jetbrains": {"air": {"fork": {"messageId": self.fork_point}}}}
            self._source = self.fork_from
            self._request(FORK, sessionId=self._source, **params)
        elif self.resume:
            method = RESUME if self.fast_resume is True and self.supports_resume else LOAD
            if method == LOAD and not self.supports_load:
                raise AgentError("This agy does not support session/load. No new session was opened.")
            self._source = self.resume
            self._request(method, sessionId=self._source, **params)
        else:
            self._request("session/new", **params)

    def capability_rows(self) -> list[str]:
        """Read-only connection summary. A supported feature is not evidence that it ran."""
        prompts = (("images", self.supports_images), ("audio", self.supports_audio),
                   ("embedded context", self.supports_embedded))
        sessions = (("load", self.supports_load), ("list", self.supports_resume_list),
                    ("resume", self.supports_resume), ("fork", self.supports_fork),
                    ("fork at message", self.supports_fork_point), ("close", self.supports_close),
                    ("additional directories", self.supports_dirs))
        controls = (("steering", self.supports_steer), ("native /usage", self.supports_usage),
                    ("model", self.choices.get("model")), ("effort", self.choices.get("thought_level")),
                    ("permission mode", self.choices.get("mode")))
        rows = [f"ACP 1 · Antigravity {self._agent_version}" if self._agent_version else "ACP 1"]
        for label, flags in (("Prompt options", prompts), ("Session options", sessions), ("Controls", controls)):
            available = ", ".join(name for name, supported in flags if supported)
            rows.append(f"{label}: {available or 'none reported'}")
        if self._extensions:
            rows.append("Advertised extensions only: " + ", ".join(self._extensions))
        if self.tier:
            rows.append("Service tier: " + self.tier)
        rows.append(f"Native commands advertised: {len(self.commands)} · Tab to browse")
        return rows

    def capability_signature(self) -> tuple[str, ...]:
        """Compare available controls, independent of wire ordering, selected values and turn traffic."""
        choices = (f"{key}: {display_text(option, 128)}" for key, options in self.choices.items()
                   for option in islice(options, 512))
        commands = (f"/{name} {self.command_hints.get(name, '')}" for name in self.commands)
        return (*self.capability_rows(), *sorted(choices), *sorted(commands))

    def activity_rows(self) -> list[str]:
        return [call.row() for call in self._activity.values()]

    def close(self) -> None:
        """Retire this binding once. The visit owns the pipes and the process."""
        if self._closed:
            return
        self._closed = True
        if self._turn and not self.stopping and self.on_question_end:
            self.on_question_end()
        self._turn = None
        self.pending = ""
        self.permission = None
        self._waiting.clear()
        self._evicted.clear()
        if self.session_id and self.supports_close:
            # Closed bindings ignore all replies. Retire the turn without
            # leaving a request that the recovery UI could mistake for work.
            frame = self._frame("session/close", sessionId=self.session_id)
            self.sequence = frame["id"]
            self.send(frame)

    def feedback(self, text: str, level: str = NOTICE_INFO) -> None:
        """Local feedback during a turn must not end a streaming reply or running tool."""
        self.transcript.add_aside(NoticeBlock(text, level))

    def _check_attachments(self, images: tuple[Frame, ...], resources: tuple[Frame, ...]) -> None:
        if images and not self.supports_images:
            raise NotQueued("This agent does not advertise image prompts.")
        if any(not _media(_object(image), "image") for image in images):
            raise NotQueued("Invalid image prompt.")
        for block in resources:
            kind = _object(block).get("type")
            if kind == "audio":
                if not self.supports_audio:
                    raise NotQueued("This agent does not advertise audio prompts.")
                if _media(block, "audio"):
                    continue
            elif kind == "resource":
                if not self.supports_embedded:
                    raise NotQueued("This agent does not advertise embedded context.")
                resource = _object(block.get("resource"))
                if (_text(resource.get("uri")) and ("text" in resource) != ("blob" in resource)
                        and isinstance(resource.get("text", resource.get("blob")), str)):
                    continue
            raise NotQueued("Invalid or unsupported ACP attachment.")

    def submit(self, text: str, *, outgoing: str | None = None, images: tuple[Frame, ...] = (),
               resources: tuple[Frame, ...] = ()) -> None:
        if self._closed or self.pending or not self.session_id or not text.strip():
            return
        if any(re.match(r"\s*/usage(?:\s|$)", line) for line in (text, outgoing or "")):
            raise NotQueued("Use the explicit native /usage control. Nothing sent.")
        self._check_attachments(images, resources)
        prompt = [{"type": "text", "text": outgoing or text}, *images, *resources]
        frame = self._frame(PROMPT, sessionId=self.session_id, prompt=prompt)
        # Run the transport's exact checks before admitting a turn or starting the transcript.
        from .antigravity import check_outbound

        check_outbound(frame)
        # Only the foreground event loop receives replies. A locally full pipe
        # must not publish a prompt, advance its id or count a turn.
        self.send(frame)
        self.inherit_effort = ""  # no unsolicited change from a late settings update mid-chat
        self.transcript.add_user(text)
        self._event("message.start")
        self.stats.start()
        self._turn = _Turn(frame["id"])
        self.sequence, self.pending = frame["id"], PROMPT

    def native_usage(self) -> bool:
        """Explicit, advertised history lookup on this connection. Never fall back to chat or another login."""
        if self._closed or self.pending or not self.session_id or not self.supports_usage:
            return False
        self._usage_text = ""
        self._request(USAGE, sessionId=self.session_id, prompt=[{"type": "text", "text": USAGE}])
        return True

    def _finish_usage(self, frame: Frame, stopped: bool) -> None:
        text, self._usage_text = self._usage_text, ""
        result = frame.get("result")
        if stopped or _object(result).get("stopReason") == "cancelled":
            self.feedback("Native /usage cancelled.")
        elif not isinstance(result, dict) or result.get("stopReason", "end_turn") != "end_turn" or not text.strip():
            self.feedback("Native /usage unavailable. Nothing was retried.", NOTICE_WARN)
        else:
            self.feedback("Antigravity /usage · includes history\n" + display_text(text, _USAGE_LIMIT, lines=True))

    def steer(self, text: str) -> bool:
        """True means sent, not accepted. Never requeue an ambiguous or refused steer."""
        turn = self._turn
        if (not self.supports_steer or not turn or turn.response is not None or self.stopping
                or len(turn.steering) >= 16 or not text.strip() or len(text) > 64000
                or text.lstrip().startswith(("/", "!"))):
            return False
        frame = self._frame(PROMPT, sessionId=self.session_id, prompt=[{"type": "text", "text": text}])
        try:
            self.send(frame)
        except NotQueued:
            return False  # No reply will come for this guidance.
        self.sequence = frame["id"]
        turn.steered = True
        turn.steering[self.sequence] = self.transcript.add_steer(text)
        return True

    def configure(self, key: str, value: str, *, reviewed: bool = False) -> bool:
        if key == "mode" and (not reviewed or value not in MODES or self.permission is not None):
            return False
        if self._closed or self.pending or not self.session_id or value not in self.choices.get(key, {}):
            return False
        self.inherit_effort = ""
        self.config_label = "effort" if key == "thought_level" else key
        self.config_deadline = time.monotonic() + 10
        self._request(CONFIGURE, sessionId=self.session_id, configId=key, value=value)
        return True

    def list_sessions(self, cursor: str = "", *, fast: bool = False) -> None:
        available = self.supports_resume_list if fast is True else self.supports_list
        if self._closed or self.pending or not self.session_id or not available:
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
            title = display_text(row.get("title"), 160)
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
        if self.pending not in (PROMPT, USAGE) or self.stopping:
            return
        self.stopping = True
        if turn := self._turn:
            # The view returns False if the form already sent its own reply, including Ctrl+C.
            unanswered = self.on_question_end() if self.on_question_end else None
            if turn.question_id is not None and unanswered is not False:
                self._cancel_question(turn.question_id)
        while self.permission:
            self.answer(None)
        self.send({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": self.session_id}})

    def _cancel_question(self, request_id: str | int) -> None:
        self.send({"jsonrpc": "2.0", "id": request_id, "result": {"action": "cancel"}})

    def _reply(self, request_id: str | int, option: str = "") -> None:
        outcome = {"outcome": "selected", "optionId": option} if option else {"outcome": "cancelled"}
        self.send({"jsonrpc": "2.0", "id": request_id, "result": {"outcome": outcome}})

    def answer(self, allow: bool | None) -> None:
        ask = self.permission
        if ask:
            self.permission = self._waiting.pop(0) if self._waiting else None
            self._reply(ask.request_id, ask.allow if allow is True else ask.deny if allow is False else "")

    def _permission_request(self, request_id: int | str, params: Frame, here: bool) -> None:
        turn = self._turn
        prior = next((ask for ask in (self.permission, *self._waiting) if ask and ask.request_id == request_id), None)
        if here and self.pending == PROMPT and not self.stopping and turn and turn.response is None:
            try:
                if not prior and len(self._waiting) >= 8:
                    raise ValueError("too many requests; ask for one action at a time")
                ask = Permission.read(request_id, params)
                if prior == ask:
                    return  # an identical retransmission cannot open another prompt
                if prior or request_id == turn.question_id:
                    raise ValueError("conflicting request identity")
                call = params["toolCall"]
                tool_id = call["toolCallId"]
                activity = self._activity.get(tool_id)
                if (call.get("sessionId", self.session_id) != self.session_id
                        or (not activity and tool_id not in self._tools and self._was_evicted(tool_id))
                        or (activity and (activity.turn != self.stats.turns or activity.finished))):
                    raise ValueError("tool does not belong to this active turn")
            except RecursionError:
                self.feedback("Permission cancelled: input too deeply nested.", NOTICE_WARN)
            except ValueError as reason:
                self.feedback(f"Permission cancelled: {reason}.", NOTICE_WARN)
            else:
                if ask.review and activity:
                    activity.review = ask.review
                    if tool := self._tools.get(tool_id):
                        tool.review = ask.review
                if self.permission:
                    self._waiting.append(ask)
                else:
                    self.permission = ask
                return
        # If the peer reused an outstanding ID with a different action, the old review must
        # no longer authorize that ID either. Retire it before sending the single cancellation.
        if prior:
            if prior is self.permission:
                self.permission = self._waiting.pop(0) if self._waiting else None
            else:
                self._waiting.remove(prior)
        self._reply(request_id)

    def receive(self, frame: Frame) -> None:
        if self._closed:
            return
        if frame.get("jsonrpc") != "2.0":
            raise AgentError("Expected an ACP 1.0 agent. Check `agy acp --help`.")
        request_id = frame.get("id")
        if "method" in frame:
            params = frame.get("params")
            if not isinstance(params, dict):
                params = {}
            bound = self.session_id or (self._source if self.pending in (LOAD, RESUME) else None)
            here = bool(bound) and params.get("sessionId") == bound
            if request_id is None:
                update = params.get("update")
                if (here and frame["method"] == "session/update" and isinstance(update, dict)
                        and update.get("sessionId", bound) == bound):
                    self._update(update)
            elif frame["method"] in ("elicitation/create", "session/request_elicitation"):
                turn = self._turn
                if (self._forms and self.on_question and here and turn and not self.stopping
                        and not self.permission and self.on_question(request_id, params)):
                    turn.question_id = request_id
                    return
                self._cancel_question(request_id)
            elif frame["method"] == "session/request_permission":
                self._permission_request(request_id, params, here)
            else:
                self.send({"jsonrpc": "2.0", "id": request_id,
                           "error": {"code": -32601, "message": "Method not supported"}})
            return
        if type(request_id) is not int or not self.pending:
            return
        unanswered = self.permission is not None
        turn = self._turn
        if turn:
            turn.receive(frame, self.transcript)
            if turn.response is None or turn.steering:
                return
            frame, self._turn = turn.response, None
            if not self.stopping and self.on_question_end:
                unanswered = bool(self.on_question_end()) or unanswered
        elif request_id != self.sequence:
            return  # stale reply; in particular, never end a different turn
        method, self.pending = self.pending, ""
        stopped = self.stopping
        self.permission = None
        self._waiting.clear()
        self.stopping = False
        self._tools.clear()
        if method == USAGE:
            self._finish_usage(frame, stopped)
            return
        if "error" in frame:
            self._previews.clear()
            error = frame["error"]
            code = error.get("code") if isinstance(error, dict) else None
            if code == -32000:
                if self.named_account:
                    raise AgentError(f"Antigravity needs sign-in for {self.named_account}. Reopen that account and "
                                     "press O to sign out, then L to sign in.")
                raise AgentError("Antigravity needs sign-in. Run `agy login` in a terminal, then try again.")
            reason = f" (ACP {code})" if type(code) is int and -(2**31) <= code < 2**31 else ""
            if method in (LOAD, RESUME):
                raise AgentError(f"agy could not reopen chat {self._source}{reason}. It may have been deleted. "
                                 "Press F on the opening screen to start a new chat instead.")
            message = f"Antigravity refused {method}{reason}."
            if method == PROMPT:
                self.stats.finish({}, stopped)
                if hint := self._limit_hint(_object(error)):
                    message += " " + hint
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
            self._open(result)
        elif method == LIST:
            self._listed(result)
        elif method == PROMPT:
            # A terminal response overtaking a live approval or form is not a completed turn.
            # Apply the same decision to the checkpoint, statistics and queue.
            if unanswered:
                result = {**result, "stopReason": "unanswered"}
            self.stats.finish(result, stopped)
            reason = result.get("stopReason")
            complete = reason == "end_turn" and not stopped
            self._finish_reply(interrupted=not complete)
            self._settle_points(complete)
            if complete and turn and not turn.steered and self.on_complete:
                self.on_complete(self.transcript)
            if reason not in ("end_turn", "cancelled"):
                hint = self._limit_hint({"message": reason})
                if reason == "max_tokens":
                    hint = "Output token limit reached. Ask for a shorter answer or split the task."
                label = reason if reason in ("max_turn_requests", "refusal", "unanswered") else "unknown reason"
                self.transcript.add_notice(f"Antigravity stopped: {hint or label + '.'}", NOTICE_WARN)
            if self.on_settled:
                queue_error = complete and turn and turn.steer_refused
                self.on_settled("error" if queue_error else _text(reason), stopped)
        else:
            if method != CONFIGURE:
                expected = self._source if method in (LOAD, RESUME) else None
                sid = result.get("sessionId", expected)
                if (not valid_session_id(sid) or (expected and expected != sid)
                        or (method == FORK and sid == self._source)):
                    raise AgentError("Antigravity returned an invalid or different session id.")
                self.session_id = sid
                self._read_tier(result)
                if "title" in result:
                    self.title = display_text(result["title"], 160)
                if method == LOAD:
                    # Load streams history before its response, not as part of our first turn.
                    self._finish_reply()
                    self._settle_points(True)
                models = result.get("models")
                if isinstance(models, dict):
                    self.model = clean_text(_text(models.get("currentModelId")))
            self._settings(result)

    def _limit_hint(self, error: Frame) -> str:
        return limit_hint(error, compact="compact" in self.commands, named=bool(self.named_account))

    def _read_tier(self, data: Frame) -> None:
        meta = native_meta(data)
        if "tier" in meta:
            self.tier = service_tier(meta["tier"])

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

    def _preview(self, key: str, role: str, text: str) -> None:
        """Remember only an agent-issued id and the first part of its streamed menu label."""
        if not self.supports_fork_point or not _message_id(key):
            return
        label = self._previews.get(key, role + " · ")
        self._previews[key] = label + text[:161 - len(label)]
        if len(self._previews) > _POINT_LIMIT:
            del self._previews[next(iter(self._previews))]

    def _settle_points(self, complete: bool) -> None:
        # Publication waits for the matching load/prompt response, including any steering acknowledgements.
        if complete and self._previews:
            known = {key for _, key in self.fork_points}
            self.fork_points.extend((display_text(label, 160), key) for key, label in self._previews.items()
                                    if key not in known)
            del self.fork_points[:-_POINT_LIMIT]
        self._previews.clear()

    def _update(self, update: Frame) -> None:
        kind = update.get("sessionUpdate")
        if kind == "session_info_update":
            self._read_tier(update)
            if "title" in update:
                self.title = display_text(update["title"], 160)
        elif kind == "available_commands_update":
            self.commands, self.command_hints = command_catalog(update.get("availableCommands"))
            self.supports_usage = self._usage_compatible and "usage" in self.commands
        elif kind == "config_option_update":
            self._settings(update)
        elif self.pending == USAGE:
            content = _object(update.get("content"))
            if kind == "agent_message_chunk" and content.get("type") == "text":
                self._usage_text += _text(content.get("text"))[:_USAGE_LIMIT + 1 - len(self._usage_text)]
        elif kind == "usage_update":
            used, size = update.get("used"), update.get("size")
            if type(used) is int and type(size) is int and 0 <= used < 2**64 and 0 < size < 2**64:
                self.usage = f"{used:,}/{size:,} ctx"
        elif kind in ("tool_call", "tool_call_update"):
            self._tool(update)
        elif self.pending in (PROMPT, LOAD):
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
                    role = "Antigravity" if kind == "agent_message_chunk" else "You"
                    self._preview(_text(update.get("messageId")), role, text)
                    if kind == "agent_message_chunk":
                        self._event("message.delta", text=text)
                    elif self.pending == LOAD:
                        if self.transcript.blocks and isinstance(self.transcript.blocks[-1], AssistantBlock):
                            self._finish_reply()
                        self.transcript.add_user(text, recorded=True)

    def _was_evicted(self, tool_id: str) -> bool:
        # Keep identity separate from display history. Once the ID budget is full,
        # require an explicit start rather than treating an old update as a new call.
        return tool_id in self._evicted or len(self._evicted) >= _EVICTED_LIMIT

    def _tool(self, update: Frame) -> None:
        tool_id = _text(update.get("toolCallId"))
        if not _opaque_id(tool_id):
            return
        status = update.get("status")
        review = auto_review(update)
        activity = self._activity.get(tool_id)
        start = update.get("sessionUpdate") == "tool_call"
        # A previously observed, still-open call can outlive the original prompt, including
        # across a queued turn. Never reopen its transcript group or accept a new title/output.
        if self.pending != LOAD and (not self._turn or (activity and activity.turn != self.stats.turns and not start)):
            if not start and activity and activity.follow and not activity.finished:
                activity.observe(status, review)
            return
        tool = self._tools.get(tool_id)
        if tool is None:
            name = display_text(update.get("name"), 96) or display_text(update.get("kind"), 96) or "tool"
            if self._turn:
                evicted = self._was_evicted(tool_id)
                if not start and (evicted or (activity and activity.finished)):
                    return
                if not start and name == "tool" and not update.get("title"):
                    return  # an unbound status-only update cannot identify a new call
                self._activity.pop(tool_id, None)
                activity = ToolActivity(self.stats.turns, name, display_text(update.get("title"), 160),
                                        follow=start and activity is None and not evicted)
                self._activity[tool_id] = activity
                if len(self._activity) > _ACTIVITY_LIMIT:
                    oldest = next(iter(self._activity))
                    del self._activity[oldest]
                    if len(self._evicted) < _EVICTED_LIMIT:
                        self._evicted.add(oldest)
            tool = self._tools[tool_id] = ToolDetail(name, review=review)
            tool.update(update)
            context = display_text(update.get("title"), 384) or tool.locations
            if review:
                context = f"{review} · {context}" if context else review
            self._event("tool.start", tool_id=tool_id, name=name, context=context)
        else:
            tool.review = review or tool.review
            tool.update(update)
        if activity and self._turn:
            activity.observe(status, review)
        if status in ("completed", "failed"):
            del self._tools[tool_id]
            self._event("tool.complete", tool_id=tool_id, **tool.completion(status == "completed"))
