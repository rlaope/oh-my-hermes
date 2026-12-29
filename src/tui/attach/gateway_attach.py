"""The OMH TUI's gateway child: Hermes' own gateway, reached the way Hermes' Ink TUI reaches it.

This file never runs on OMH's interpreter and nothing in `omh` imports it.
`omh.tui.gateway.gateway_spawn` runs it as a script on Hermes' interpreter
(`HERMES_PYTHON`, with the import path Hermes' launcher handed the frontend),
where `python -m tui_gateway.entry` ran before. Its directory holds no module
named like one of Hermes', so the script's directory on the import path
shadows nothing. It speaks to the OMH TUI over stdio as the stdio entry does
(newline JSON-RPC), and picks how to reach Hermes by what this Hermes install
has, never by what an error said:

* A Hermes with the shared-gateway attach API (`ensure_gateway_runtime`,
  `gateway_ws_target`, `connect_private`, and the `websockets` client it
  ships) is attached to as Ink attaches (`ui-tui/scripts/gateway_bootstrap.py`,
  `gatewayClient.ts`): the profile's gateway is ensured (started with idle
  exit when none runs) or found, a session ticket is minted over its private
  control socket (on Windows, where that endpoint is a named pipe, Hermes'
  own `attach_gateway` ensures the gateway and mints the ticket, as Ink's
  bootstrap does; Hermes 0.23.1 and later ship it), and its loopback
  WebSocket is dialled with that ticket.
  Since Hermes 9595c3f345 the stdio entry refuses a home a running gateway
  owns, so on such a Hermes this is the way in, gateway running or not, as it
  is for Ink.
* A Hermes without that API runs its stdio entry in this process
  (`tui_gateway.entry.main`), which is what the TUI spawned before.

Attached, the owner speaks Hermes' canonical session wire, which differs from
the stdio entry's in a closed set of places. `Adapter` translates those, after
`canonicalGateway.ts` and Ink's shared-control and image handling as of Hermes
4d04303818 (2026-10-21), and passes every other frame through unchanged:

* `session.create` carries the launch policy the stdio entry read from its
  own environment (`launch_options`: model, provider, toolsets, skills, the
  launcher's client environment, `--yolo` and the other launch flags) with
  `source: tui` and a fresh `request_id`, checked against the owner's
  `runtime.describe` contract. Those variables leave this process before a
  gateway may be started from it, as Hermes' own bootstrap removes them.
* `session.resume` asks for the display projection; a create or resume
  answer's `display_messages` are its `messages`, and an approval or clarify
  still open in it is sent as a request.
* `session.resume` with `lazy` (the subagent session view's watch of a child,
  which only Hermes' stdio entry serves) is answered here, never sent: the
  owner refuses the key, and a plain resume would mount the child read-only
  (empty while it runs) and become the session `shell.exec` runs in. The
  refusal (REFUSED, LAZY_WATCH_UNSUPPORTED) moves nothing; the view reads that
  child with `session.transcript {subagent_id, cursor}`, which passes through.
* `session.close` is the owner's `session.detach` of this connection's view.
* `prompt.submit` gets an `input_id` and the images queued for its session;
  one that truncates (a rewind) first reads the session's revision and
  rewinds through the owner's revision-fenced `session.mutate`.
* `config.set model` (a `/model` switch of this session) is the owner's
  revision-fenced `session.mutate model`, read and sent as Ink's
  `canonicalSessionControls.ts` does, and answered in the stdio entry's
  shape: the model (and the provider the owner committed), `deferred` while a turn runs, or `confirm_required` and
  Hermes' message for a guarded target; the owner's one-time token for that
  target is kept and rides the same switch sent again with
  `confirm_expensive_model`. Every other `config.set` passes.
* `session.project` is private to this child: the owner's revision-fenced `session.mutate sidebar`, then
  for an explicit or missing-folder move only, `workspace` at the confirmed revision and generation.
* `session.title` with a title (the session picker's rename) and
  `session.delete` (its delete) are the owner's revision-fenced
  `session.mutate rename` (`{title}`, at the revision only: a metadata edit
  carries no generation fence) and `session.mutate delete` (at the revision
  and the generation), read first by a `session.resume` as Ink's
  `mutateCanonical` reads them, and answered in the stdio entry's shapes
  (`{title}`, `{deleted}`). That read attaches this connection to the
  session; unless this connection already viewed it, the attachment is
  handed back with a plain `session.detach` once the edit is answered (a
  deleted session excepted), as Ink's `useSessionDelete.ts` hands back a
  refused delete's. The extra Ctrl+D confirms the lost turn and any
  counted queued inputs. Cancel those first, then `prompt.resolve_unknown`;
  reread and use the same fenced delete. No prompt is submitted.
* `session.steer` and `session.redirect` get the execution generation of the turn they steer,
  `shell.exec` the session it runs in, and `session.list` is the owner's live
  listing followed by its stored one.
* `session.interrupt` gets the execution generation of the turn it stops, as
  Ink's `interruptTurn` sends it; the owner refuses any other generation
  (`stale_generation`). Refused so, or with no generation known, it reads the
  session (`session.resume`) and sends once more at the generation read, only
  while that read says a turn runs.
* `image.attach`, an image `input.detect_drop` and `clipboard.paste` stage
  the image with Hermes' own `image.attach_bytes` (or Hermes' clipboard
  helper, into Hermes' image staging directory) and queue it for the
  session's next prompt, as the stdio entry queued it; `image.attach_bytes`
  stages the bytes the TUI sends the same way; `image.detach` takes one out
  of that queue by the path it was answered with. A drop that is not an image is answered as no drop, as
  Ink answers it, so the TUI pastes the text.
* `slash.exec` goes as sent; when the owner refuses a command in
  `SLASH_VERBS` with `unsupported_command` (`/compress`, `/branch`,
  `/retry`, `/undo`, `/stop`, `/bg`, `/btw`, `/rollback`, `/reload`,
  `/reload-mcp`, `/tools`, `/plugins`, `/config`), it runs through the
  owner's own call for it, as Ink sends it (`session.mutate`,
  `process.stop`, `prompt.background`, ...), answered in `slash.exec`'s shape.
* An approval or one-question clarify arrives as an event and is answered
  with `approval.respond` / `clarify.respond`; here it is the server request
  the TUI answers, and its `.settled` event, or the session's detach, a
  withdrawal.
* A lifecycle event (`session.info`, `message.start`, `message.complete`, a
  stamped `error`) from an older execution generation or another owner
  epoch is dropped, as Ink's `fenceLifecycleEvent` drops it, so an
  interrupted turn's late end does not end the next one.

It keeps no frame beyond the call it is translating and writes nothing itself;
the only file written for it is a pasted clipboard image, by Hermes' own
clipboard helper, where Hermes stages images. The only connections it opens
are the ones Hermes' own Ink TUI opens: Hermes' private control socket and
the gateway's loopback WebSocket, both of the person's own Hermes home.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import signal
import sys
import threading
from typing import Any
import uuid

_PICKER_SOURCE_LIMIT = 200  # the owner's maximum per request
_PICKER_STORED_PAGE_BUDGET = 2  # sparse history must not keep the picker waiting to fill its page
# Desktop's conversations omit background runs. A local-* id is not a source: real chats use that prefix too.
_PICKER_NOISE_SOURCES = frozenset({"acp", "cron", "kanban", "oneshot", "subagent", "tool"})

TO_CLIENT = "client"
TO_OWNER = "owner"
Action = tuple[str, dict[str, Any]]

# What `ui-tui/scripts/gateway_bootstrap.py` removes before it may start a gateway: launch policy travels in
# session.create, and a gateway started from this process must not take it as every later session's default.
LAUNCH_POLICY_ENV = (
    "HERMES_MODEL", "HERMES_INFERENCE_MODEL", "HERMES_TUI_PROVIDER", "HERMES_INFERENCE_PROVIDER",
    "HERMES_TUI_TOOLSETS", "HERMES_TUI_SKILLS", "HERMES_CWD", "TERMINAL_CWD", "HERMES_YOLO",
    "HERMES_ACCEPT_HOOKS", "HERMES_TUI_CHECKPOINTS", "HERMES_TUI_PASS_SESSION_ID", "HERMES_KANBAN_BOARD",
    "HERMES_TUI_CLIENT_ENV",
)
# `canonicalGateway.ts` `localCreationOptions`: launch flags that ride session.create as `true`.
LAUNCH_FLAG_ENV = (
    ("yolo", "HERMES_YOLO_MODE"), ("ignore_rules", "HERMES_IGNORE_RULES"), ("safe_mode", "HERMES_SAFE_MODE"),
    ("ignore_user_config", "HERMES_IGNORE_USER_CONFIG"), ("checkpoints", "HERMES_TUI_CHECKPOINTS"),
    ("pass_session_id", "HERMES_TUI_PASS_SESSION_ID"), ("accept_hooks", "HERMES_ACCEPT_HOOKS"),
)
TRUTHY = frozenset({"1", "true", "yes", "on"})
TOOL_PROGRESS_MODES = frozenset({"off", "new", "all", "verbose"})
TOOL_PROGRESS_ENV = "HERMES_TUI_TOOL_PROGRESS"

APPROVAL_CHOICES = frozenset({"once", "session", "always", "deny"})
# The events Ink fences by execution generation and owner epoch (`gatewayCanonicalEvents.ts` `fenceLifecycleEvent`).
LIFECYCLE_EVENTS = frozenset({"session.info", "message.start", "message.complete", "error"})
# `useSessionLifecycle.ts`: the stamp of a view the TUI closes for good, applied once no other viewer is left.
CLOSE_END_REASON = "tui_close"
REFUSED = 4001  # the owner's own refusal code; not a drift code (4000, -32601), so the TUI keeps the session
# `gateway_contract.LAZY_WATCH_UNSUPPORTED`, the same text: this file imports nothing of `omh`.
LAZY_WATCH_UNSUPPORTED = "lazy watch unsupported on the shared gateway"
PARAM_REJECTED = 4000
STALE_GENERATION = "stale_generation"  # the owner's refusal of a control sent for a generation it has moved past
NOT_FOUND = 4016  # the stdio entry's "image not found" / "unsupported image"
ANSWER_NOTICE_KEY = "omh-attach-answer"
ANSWER_NOTICE_TTL_MS = 15000
# The images the owner admits (`gateway/session_ingress_media.py`), by their first bytes, and Ink's size cap.
IMAGE_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)
MAX_IMAGE_BYTES = 20 * 1024 * 1024
# The type of a file the owner staged, by the suffix it named it with (`_sniff_image_ext`).
IMAGE_SUFFIX_MIMES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
                      ".webp": "image/webp"}
TICKET_TIMEOUT_SECONDS = 5
# The `/model` flags the owner's model switch takes, as `canonicalSessionControls.ts` `modelPayload` reads them:
# `--session` (and Ink's `--tui-session`) say what a switch here always is, `--provider <slug>` names the route
# and `--reasoning <level>` commits a level with the pick. Any other flag (`--global`, `--once`, `--refresh`) is
# refused with the owner's own reason before anything is sent: a session cannot write every new session's default.
MODEL_SESSION_FLAGS = frozenset({"--session", "--tui-session"})
MODEL_REASONING_LEVELS = frozenset({
    "none", "false", "disabled", "minimal", "low", "medium", "high", "xhigh", "max", "ultra",
})
UNSUPPORTED_MODEL_OPTIONS = "unsupported_model_options"
UNSUPPORTED_COMMAND = "unsupported_command"
# Hermes' commands the owner's `slash.exec` refuses (`unsupported_command`, `gateway/session_commands.py`) and runs
# through a verb of its own instead, as Ink runs each on a shared gateway (`ui-tui/src/app/slash/`): the name typed,
# lowercased, Hermes' registry aliases (`/compact`, `/fork`) and Ink's (`/background`) included, to the command.
SLASH_VERBS = {
    "compress": "compress", "compact": "compress", "branch": "branch", "fork": "branch", "retry": "retry",
    "undo": "undo", "stop": "stop", "bg": "bg", "background": "bg", "btw": "btw", "rollback": "rollback",
    "reload": "reload", "reload-mcp": "reload-mcp", "reload_mcp": "reload-mcp", "tools": "tools",
    "plugins": "plugins", "config": "config",
}
# `canonicalSessionCommands.ts` `isUserTurn`: a row carrying one of these is a compression's handoff, not a turn.
COMPACTION_MARKERS = ("[CONTEXT COMPACTION", "[CONTEXT SUMMARY]:", "[END OF PRIOR CONTEXT")
# `retryText`: the content parts /retry can send again as text; any other part (an image) has no replay.
TEXT_PARTS = frozenset({"input_text", "output_text", "text"})
# Ink's `/reload-mcp now`: the words that confirm a reload of every chat of the profile.
RELOAD_MCP_CONFIRM_WORDS = frozenset({"always", "approve", "now", "once", "yes"})
ENSURE_TIMEOUT_SECONDS = 30
# What this child exits with when the gateway is there but not answering yet, so the TUI waits and tries again
# instead of falling back (`omh.tui.gateway.GATEWAY_NOT_READY_EXIT`, the same number): Hermes' verdict that the
# gateway is starting or draining (a restart), or a control socket or WebSocket that is missing, refuses, or is
# silent. EX_UNAVAILABLE. A refusal of this client (a bad ticket, an upgrade turned down) stays 1.
NOT_READY_EXIT = 69
# The socket failures that mean the gateway is not answering yet: refused or reset, silent, or its socket not there
# (a restart removes and recreates it). A denied socket (PermissionError) and any other OSError stay 1.
NOT_READY_OS_ERRORS = (ConnectionError, TimeoutError, FileNotFoundError)
GOING_AWAY = 1001  # the WebSocket close code of a server going down (RFC 6455): a gateway that restarts
NOT_READY_STATES = frozenset({"starting", "draining"})
NOT_READY_REASONS = frozenset({"control_timeout", "runtime_exited"})
# Windows: Hermes' `mint_ticket` reports a failed control-pipe exchange as `TicketUnavailable(type(exc).__name__)`.
# These are the names of `NOT_READY_OS_ERRORS` and their subclasses (an absent pipe, a deadline, a pipe that closed),
# so a gateway coming up there is waited for as it is on POSIX.
NOT_READY_TICKET_REASONS = frozenset({
    "BrokenPipeError", "ConnectionAbortedError", "ConnectionError", "ConnectionRefusedError", "ConnectionResetError",
    "FileNotFoundError", "TimeoutError",
})
# Hermes' gateway control endpoint is a Unix-domain socket only off Windows. On Windows the grant takes the attach
# Hermes' own Ink bootstrap takes (`ui-tui/scripts/gateway_bootstrap.py`), which mints the ticket its own way.
WINDOWS = os.name == "nt"
OPEN_TIMEOUT_SECONDS = 10
STDIN_READ_BYTES = 64 * 1024
# After the TUI closes its input: how long the answers to calls already sent (the last session's detach) may take.
# The TUI waits 0.5 s, then terminates, then waits 2 s more before the kill (`app.CLOSE_GRACE_SECONDS`,
# `app.TERMINATE_GRACE_SECONDS`): this ends inside that, and a loopback detach answers in milliseconds.
DRAIN_SECONDS = 1.5


def _whole(value: object) -> bool:
    """An int that is not a bool, as a JSON integer arrives."""
    return isinstance(value, int) and not isinstance(value, bool)


# What names the same conversation across the owner's live and stored answers: the id the row is listed under, the
# id it resolves to, and the root of the lineage it belongs to (a compressed session is listed by its tip).
CONVERSATION_IDS = ("id", "resolved_id", "_lineage_root_id")

# What one listing row's latest activity is, in the order the answers name it: an owner that fills its picker
# answers `activity_at`, and a live row is timed by when it started.
ACTIVITY_FIELDS = ("activity_at", "last_active_at", "last_active", "started_at")


def _activity_at(row: dict[str, Any]) -> float:
    """The row's latest activity in seconds (one given in milliseconds is scaled down); 0 when it names none."""
    for name in ACTIVITY_FIELDS:
        value = row.get(name)
        if isinstance(value, int | float) and not isinstance(value, bool) and value > 0:
            number = float(value)
            return number / 1000 if number > 1e11 else number
    return 0.0


def _picker_conversation(row: dict[str, Any], *, live: bool = False) -> bool:
    """Desktop-like conversation feed; canonical local-* ids are not the noisy cron source.

    A missing count from an older owner is unknown rather than empty. An empty live chat remains selectable before
    its first message; stored zero-message runs do not crowd the conversation list.
    """
    source = row.get("source")
    return (isinstance(row.get("id"), str) and bool(row["id"])
            and (not isinstance(source, str) or source.strip().lower() not in _PICKER_NOISE_SOURCES)
            and (live or row.get("message_count") != 0))


def _same_conversations(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per conversation: rows sharing an id, a resolved id or a lineage root are merged, newest activity
    first. What only one of them carries is kept -- a stored row's title and preview, a live row's running state --
    and a row either half calls not resumable stays that way, since that says who owns it."""
    merged: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    for row in rows:
        names = [row[field] for field in CONVERSATION_IDS if isinstance(row.get(field), str) and row[field]]
        found = next((by_id[name] for name in names if name in by_id), None)
        if found is None:
            found = dict(row)
            merged.append(found)
        else:
            for metadata_key in ("title", "preview", "source", "workspace", "cwd", "model", "git_branch"):
                if not found.get(metadata_key) and row.get(metadata_key):
                    found[metadata_key] = row[metadata_key]
            if isinstance(row.get("message_count"), int) and row["message_count"] > (found.get("message_count") or 0):
                found["message_count"] = row["message_count"]
            if row.get("running"):
                found["running"] = True
            if row.get("resumable") is False:
                found["resumable"] = False
            if row.get("owner_runtime") and not found.get("owner_runtime"):
                found["owner_runtime"] = row["owner_runtime"]
            if max(_activity_at(found), _activity_at(row)):
                found["activity_at"] = max(_activity_at(found), _activity_at(row))
        for name in names:
            by_id[name] = found
    merged.sort(key=_activity_at, reverse=True)
    return merged


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in TRUTHY


def launch_options(env: Mapping[str, str]) -> dict[str, Any]:
    """The session.create parameters this launch asks for, read as `canonicalGateway.ts` reads them."""
    options: dict[str, Any] = {}
    for name, variable in (("model", "HERMES_MODEL"), ("provider", "HERMES_TUI_PROVIDER"), ("cwd", "HERMES_CWD")):
        if env.get(variable):
            options[name] = env[variable]
    if env.get("HERMES_TUI_TOOLSETS"):
        options["toolsets"] = env["HERMES_TUI_TOOLSETS"].split(",")
    skills: list[str] = []
    for skill in env.get("HERMES_TUI_SKILLS", "").replace("\n", ",").split(","):
        if skill.strip() and skill.strip() not in skills:
            skills.append(skill.strip())
    if skills:
        options["skills"] = skills
    client_env = _client_env(env.get("HERMES_TUI_CLIENT_ENV", ""))
    if client_env is not None:
        options["client_env"] = client_env
    turns = env.get("HERMES_TUI_MAX_TURNS", "")
    if turns:
        try:
            options["max_turns"] = int(turns)
        except ValueError:
            options["max_turns"] = turns.strip()
    for name, variable in LAUNCH_FLAG_ENV:
        if _truthy(env.get(variable)):
            options[name] = True
    return options


def _client_env(raw: str) -> dict[str, str] | None:
    """The launcher's allowlisted shell environment; an unreadable hand-off sends nothing."""
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if isinstance(value, dict) and all(isinstance(item, str) for item in value.values()):
        return value
    return None


def launch_tool_progress(env: Mapping[str, str]) -> str | None:
    """`hermes --tui -v` / `-Q`: the session's tool-progress mode, pinned right after creation.

    Raises on a value Hermes does not have, as Ink refuses the launch rather than drop it.
    """
    raw = env.get(TOOL_PROGRESS_ENV, "").strip().lower()
    if not raw:
        return None
    if raw not in TOOL_PROGRESS_MODES:
        raise ValueError(f"{TOOL_PROGRESS_ENV}={raw} is not one of {', '.join(sorted(TOOL_PROGRESS_MODES))}")
    return raw


def image_mime(data: bytes) -> str | None:
    """The image type the owner admits for these bytes, or None."""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return next((mime for signature, mime in IMAGE_SIGNATURES if data.startswith(signature)), None)


def _row_text(content: object) -> object:
    """A stored multipart row as display text (`canonicalGateway.ts` `rowText`)."""
    if not isinstance(content, list):
        return content
    parts: list[str] = []
    for part in content:
        if isinstance(part, str):
            parts.append(part)
        elif isinstance(part, dict) and isinstance(part.get("text"), str):
            parts.append(part["text"])
        elif isinstance(part, dict) and part.get("type"):
            kind = str(part["type"])
            parts.append("[image]" if "image" in kind else f"[{kind}]")
    return "\n".join(part for part in parts if part)


def _unique_tool_rows(rows: list[Any]) -> dict[str, dict[str, Any] | None]:
    by_id: dict[str, dict[str, Any] | None] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("role") != "tool":
            continue
        call_id = row.get("tool_call_id")
        if isinstance(call_id, str) and call_id:
            by_id[call_id] = None if call_id in by_id else row
    return by_id


def _restore_ui_results(display: list[Any], stored: list[Any]) -> list[Any]:
    """The compact projection carries arguments but omits the result of `omh_ui`. Restore only its matching result."""
    if not any(isinstance(row, dict) and row.get("role") == "tool" and row.get("name") == "omh_ui" for row in display):
        return display
    projected, receipts = _unique_tool_rows(display), _unique_tool_rows(stored)
    rows = []
    for row in display:
        if isinstance(row, dict) and row.get("role") == "tool" and row.get("name") == "omh_ui":
            call_id = row.get("tool_call_id")
            receipt = receipts.get(call_id) if isinstance(call_id, str) and projected.get(call_id) is row else None
            result = receipt.get("content") if receipt is not None and receipt.get("tool_name") == "omh_ui" else None
            row = {**row, "content": result}
        rows.append(row)
    return rows


def snapshot_result(value: dict[str, Any]) -> dict[str, Any]:
    """A create or resume answer as the stdio entry shaped it: `messages` are display rows."""
    stored = value.get("messages")
    if isinstance(stored, list):
        stored = [
            {**row, "text": _row_text(row.get("content")), "name": row.get("tool_name")} if isinstance(row, dict) else row
            for row in stored
        ]
    result = {key: item for key, item in value.items() if key != "display_messages"}
    display = value.get("display_messages")
    if isinstance(display, list):
        display = _restore_ui_results(display, stored if isinstance(stored, list) else [])
    result["messages"] = display if isinstance(display, list) else stored
    result["stored_messages"] = stored
    return result


@dataclass(frozen=True)
class LocalImage:
    """An image file the person named, read for staging."""

    path: Path
    remainder: str
    data: bytes
    mime: str


class HermesFiles:
    """The person's image files, found with Hermes' own path helpers (`hermes_cli.cli_terminal_input`).

    Each method raises `ValueError` with the reason the TUI shows.
    """

    def image(self, raw: str, cwd: str = "") -> LocalImage:
        """`image.attach`'s path, with the text after it (`/image shot.png what is this?`).

        A relative path is read against `cwd`, the session's workspace: Hermes'
        helper reads it against `TERMINAL_CWD`, which this process removed
        before it could start a gateway (`LAUNCH_POLICY_ENV`), so it is set for
        the call only.
        """
        try:
            from hermes_cli.cli_terminal_input import _resolve_attachment_path, _split_path_input
        except ImportError as error:
            raise ValueError(f"this Hermes has no attachment path helper ({error})") from None
        previous = os.environ.get("TERMINAL_CWD")
        if cwd:
            os.environ["TERMINAL_CWD"] = cwd
        try:
            path, remainder = _resolve_attachment_path(raw), ""
            if path is None:
                token, remainder = _split_path_input(raw)
                path = _resolve_attachment_path(token)
        finally:
            if previous is None:
                os.environ.pop("TERMINAL_CWD", None)
            else:
                os.environ["TERMINAL_CWD"] = previous
        if path is None:
            raise ValueError(f"image not found: {raw.strip()}")
        return self.read(path, remainder)

    def dropped_image(self, text: str, cwd: str = "") -> LocalImage | None:
        """The image a pasted path names, as `cli._detect_file_drop` finds it; None for anything else."""
        stripped = text.strip()
        unquoted = stripped[1:] if stripped[:1] in ("'", '"') else stripped
        if not unquoted.startswith(("/", "~", "./", "../", "file://")):
            return None
        try:
            return self.image(stripped, cwd)
        except ValueError:
            return None

    def read(self, path: Path, remainder: str = "") -> LocalImage:
        try:
            size = path.stat().st_size
            if size > MAX_IMAGE_BYTES:
                raise ValueError(f"image too large: {path.name} ({size} bytes; {MAX_IMAGE_BYTES} at most)")
            data = path.read_bytes()
        except OSError as error:
            raise ValueError(f"image not readable: {path.name} ({error.strerror or error})") from None
        mime = image_mime(data)
        if mime is None:
            raise ValueError(f"unsupported image: {path.name} (PNG, JPEG, GIF or WebP)")
        return LocalImage(path, remainder, data, mime)

    def clipboard(self) -> tuple[Path, str] | None:
        """The clipboard's image, saved by Hermes' clipboard helper where Hermes stages images; None without one."""
        try:
            from gateway.platforms.base import get_image_cache_dir
            from hermes_cli.clipboard import save_clipboard_image
        except ImportError as error:
            raise ValueError(f"this Hermes has no clipboard helper ({error})") from None
        path = Path(get_image_cache_dir()) / f"clip_{uuid.uuid4().hex}.png"
        if not save_clipboard_image(path):
            return None
        return path, "image/png"


@dataclass
class _Shown:
    """An owner prompt the TUI is answering as a server request."""

    kind: str
    session_id: str
    prompt_id: str
    generation: object


@dataclass
class _Session:
    subscription_id: str = ""
    generation: object = None  # the execution generation it runs, from its snapshot and moved on by its events
    epoch: object = None  # the owner epoch of its snapshot
    images: list[dict[str, str]] = field(default_factory=list)  # [{path, mime}] for the next prompt
    cwd: str = ""  # its workspace, which a relative image path is read against


def _reply(request_id: object, result: dict[str, Any]) -> Action:
    return TO_CLIENT, {"jsonrpc": "2.0", "id": request_id, "result": result}


def _output(request_id: object, text: str) -> Action:
    """A command's answer as `slash.exec` gives it: text the TUI shows under the command."""
    return _reply(request_id, {"type": "exec", "output": text})


def _checkpoints(result: dict[str, Any]) -> str:
    """`rollback.list`'s answer as lines: one per checkpoint, numbered as `/rollback <n>` takes them."""
    if result.get("enabled") is not True:
        return "Checkpoints are off for this session: `checkpoints.enabled` in Hermes' config.yaml turns them on."
    rows = [row for row in result.get("checkpoints") or [] if isinstance(row, dict)]
    if not rows:
        return "No checkpoints yet."
    lines = [
        f"{index}. {str(row.get('hash') or '')[:10]}  "
        f"{' · '.join(str(row[key]) for key in ('timestamp', 'message') if row.get(key)) or '(no details)'}"
        for index, row in enumerate(rows, 1)
    ]
    return "\n".join([*lines, "/rollback diff <n> shows one; /rollback <n> [file] restores it."])


def _refuse(request_id: object, code: int, message: str, data: dict[str, Any] | None = None) -> Action:
    error: dict[str, Any] = {"code": code, "message": message, **({"data": data} if data else {})}
    return TO_CLIENT, {"jsonrpc": "2.0", "id": request_id, "error": error}


def _withdrawal(session_id: object, request_id: str) -> Action:
    """The stdio entry's withdrawal of a request it asked (`request.cancel`), matched by the TUI by id."""
    return TO_CLIENT, _event("request.cancel", session_id, {"id": request_id, "request_ids": [request_id]})


def _refusal(error: dict[str, Any]) -> str:
    """An owner refusal's reason code (`error.data.reason`, else its message)."""
    data = error.get("data") if isinstance(error.get("data"), dict) else {}
    return str(data.get("reason") or error.get("message") or "")


def _picker_lost_turn(snapshot: dict[str, Any]) -> dict[str, Any] | None:
    """The exact paused FIFO: one lost head, then only identifiable queued inputs on that session."""
    pending, session_id = snapshot.get("pending"), snapshot.get("session_id")
    if (snapshot.get("running") is not False or not isinstance(pending, list) or not pending
            or not isinstance(session_id, str) or not session_id.strip() or not isinstance(pending[0], dict)):
        return None
    row = pending[0]
    ref, admission, generation = row.get("ref"), row.get("admission_id"), row.get("execution_generation")
    if (row.get("status") != "unknown" or not isinstance(ref, dict) or ref.get("session_id") != session_id
            or not isinstance(admission, str) or not admission.strip()
            or not isinstance(generation, int) or isinstance(generation, bool) or generation < 1
            or not _whole(snapshot.get("execution_generation")) or snapshot["execution_generation"] != generation):
        return None
    # Cancellation can wake the drain. Do not rely on an automated head staying paused when that happens.
    if len(pending) > 1 and (row.get("automation") or row.get("display_kind") == "hidden"):
        return None
    queued: list[str] = []
    for follower in pending[1:]:
        if (not isinstance(follower, dict) or follower.get("status") != "queued" or follower.get("ref") != ref
                or follower.get("execution_generation") is not None or follower.get("display_kind") == "hidden"):
            return None
        ticket = follower.get("admission_id")
        if not isinstance(ticket, str) or not ticket.strip() or ticket == admission or ticket in queued:
            return None
        queued.append(ticket)
    return {"session_id": session_id, "admission_id": admission, "execution_generation": generation,
            **({"queued_admission_ids": queued} if queued else {})}


def _reason(error: dict[str, Any]) -> str:
    """An owner refusal in words: its reason, and the detail it gave."""
    data = error.get("data") if isinstance(error.get("data"), dict) else {}
    reason = str(error.get("message") or error.get("code") or "refused")
    detail = data.get("detail")
    return f"{reason}: {detail}" if isinstance(detail, str) and detail else reason


def model_payload(value: str) -> dict[str, str] | None:
    """The owner's `session.mutate model` payload for a `/model` value; None for a form the owner does not take."""
    words = value.split()
    if not words or words[0].startswith("-"):
        return None
    payload, rest = {"model": words[0]}, words[1:]
    while rest:
        flag = rest.pop(0)
        if flag in MODEL_SESSION_FLAGS:
            continue
        if flag == "--provider" and rest and not rest[0].startswith("-"):
            payload["provider"] = rest.pop(0)
        elif flag == "--reasoning" and rest and rest[0].lower() in MODEL_REASONING_LEVELS:
            payload["reasoning"] = rest.pop(0).lower()
        else:
            return None
    return payload


def _user_turn(row: object) -> bool:
    """A turn the person typed that /undo or /retry can take back (Ink's `isUserTurn`): not a display-only row
    other than a steer, not one a compression archived or left as its handoff."""
    if not isinstance(row, dict) or row.get("role") != "user" or not _whole(row.get("row_id")) or row.get("archived"):
        return False
    content = row.get("content")
    return (not row.get("display_kind") or row.get("display_kind") == "steer") and not (
        isinstance(content, str) and any(marker in content for marker in COMPACTION_MARKERS))


def retry_text(content: object) -> str | None:
    """The text /retry sends again (Ink's `retryText`): "" when the turn has none, None when it carries an image or
    a part with no text replay."""
    parts = [content] if isinstance(content, str) else content if isinstance(content, list) else [None]
    text = ""
    for part in parts:
        if isinstance(part, str):
            text += part
        elif (isinstance(part, dict) and part.get("type") in TEXT_PARTS and isinstance(part.get("text"), str)
              and len(part) == 2):
            text += part["text"]
        else:
            return None
    return text if text.strip() else ""


def _plural(count: int, word: str, words: str = "") -> str:
    return f"{count} {word if count == 1 else words or word + 's'}"


def config_lines(value: object, prefix: str = "") -> list[str]:
    """`config.get full`'s settings as `key.sub: value` lines, nested keys joined."""
    if not isinstance(value, dict):
        return [f"{prefix}: {json.dumps(value)}"] if prefix else []
    lines: list[str] = []
    for key, item in value.items():
        name = f"{prefix}.{key}" if prefix else str(key)
        lines += config_lines(item, name) if isinstance(item, dict) and item else [f"{name}: {json.dumps(item)}"]
    return lines


def _event(kind: str, session_id: object, payload: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "method": "event", "params": {"type": kind, "session_id": session_id, "payload": payload}}


class Adapter:
    """Translation between the stdio entry's wire (the TUI's side) and the owner's canonical wire.

    `from_client` and `from_owner` each take one frame and return the frames
    to send, in order, each addressed to the TUI or to the owner. The calls
    this adapter makes itself carry string ids it never reuses, so they meet
    neither the TUI's integer ids nor the owner's server-request ids. The only
    I/O is `files`, which reads an image the person named.
    """

    def __init__(self, options: dict[str, Any], tool_progress: str | None = None,
                 files: HermesFiles | None = None, new_id: Callable[[], str] = lambda: uuid.uuid4().hex,
                 cwd: str = "") -> None:
        self.options = options
        self.tool_progress = tool_progress
        self.cwd = cwd  # the launch's workspace, for a session whose own is not known
        self.files = files or HermesFiles()
        self.new_id = new_id
        self.contract: dict[str, Any] | None = None  # `runtime.describe`'s session_create, once answered
        self.capabilities: frozenset[str] = frozenset()  # what `runtime.describe` says the owner's listing knows
        # Opaque continuations issued to this TUI. Bound retained state if the picker was closed without paging.
        self.list_pages: dict[str, Callable[[object], list[Action]]] = {}
        self.held: list[dict[str, Any]] = []  # calls that need runtime.describe before being sent
        self.sessions: dict[str, _Session] = {}
        self.current = ""  # the session the TUI last opened
        self.shown: dict[str, _Shown] = {}  # request id the TUI answers -> the owner prompt it stands for
        self.calls: dict[object, str] = {}  # TUI call id -> method, for the calls whose answer is translated
        self.own: dict[str, Callable[[dict[str, Any]], list[Action]]] = {}  # this adapter's calls -> continuation
        self.model_confirms: dict[tuple[object, str], str] = {}  # (session, model value) -> the owner's confirm token
        self._serial = 0

    # ── what the owner is asked first ──

    def describe(self) -> list[Action]:
        """Ask the owner for its session contract and listing capabilities."""
        return [self._call("runtime.describe", {}, self._on_described)]

    def _on_described(self, frame: dict[str, Any]) -> list[Action]:
        result = frame.get("result")
        contract = result.get("session_create") if isinstance(result, dict) else None
        capabilities = result.get("capabilities") if isinstance(result, dict) else None
        self.capabilities = frozenset(name for name in capabilities if isinstance(name, str)) \
            if isinstance(capabilities, list) else frozenset()
        if isinstance(contract, dict):
            self.contract = contract
        else:
            error = frame.get("error") if isinstance(frame.get("error"), dict) else {}
            self.contract = {"refused": _reason(error) if error else "no session contract"}
        held, self.held = self.held, []
        return [action for call in held for action in self.from_client(call)]

    # ── the TUI's frames ──

    def from_client(self, frame: dict[str, Any]) -> list[Action]:
        method = frame.get("method")
        request_id = frame.get("id")
        if not isinstance(method, str):
            if isinstance(request_id, str) and request_id in self.shown:
                return self._answer_shown(self.shown.pop(request_id), frame)
            return [(TO_OWNER, frame)]  # an answer to one of the owner's own requests (sudo, secret, ...)
        params = frame.get("params")
        params = dict(params) if isinstance(params, dict) else {}
        translate = {
            "session.create": self._create,
            "session.resume": self._resume,
            "session.close": self._close,
            "prompt.submit": self._submit,
            "session.steer": self._steer,
            "session.redirect": self._redirect,
            "session.interrupt": self._interrupt,
            "config.set": self._config_set,
            "shell.exec": self._shell,
            "session.list": self._list,
            "session.active_list": self._active_list,
            "session.title": self._rename,
            "session.delete": self._delete,
            "session.project": self._project,
            "image.attach": self._attach,
            "image.attach_bytes": self._attach_bytes,
            "image.detach": self._detach_image,
            "input.detect_drop": self._drop,
            "clipboard.paste": self._paste,
            "slash.exec": self._slash,
        }.get(method)
        if translate is None:
            return [(TO_OWNER, frame)]
        return translate(request_id, params)

    def _forward(self, request_id: object, method: str, params: dict[str, Any], translated: bool = True) -> Action:
        if translated:
            self.calls[request_id] = method
        return TO_OWNER, {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}

    def _active_list(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        # Older shared owners may fall back to a sidecar that lists live sessions across profiles.
        # The newer cursor-capable session authority owns this verb and enforces the profile scope.
        if "session-list-cursor-v1" not in self.capabilities:
            return [_reply(request_id, {"sessions": []})]
        return [self._forward(request_id, "session.active_list", params, translated=False)]

    def _create(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        if self.contract is None:
            self.held.append({"jsonrpc": "2.0", "id": request_id, "method": "session.create", "params": params})
            return []
        refused = self.contract.get("refused")
        if refused:
            return [_refuse(request_id, REFUSED, f"Hermes' gateway did not describe its session contract ({refused})")]
        sources = self.contract.get("sources")
        accepted = self.contract.get("parameters")
        accepted = set(accepted) if isinstance(accepted, list) else set()
        if not isinstance(sources, list) or "tui" not in sources:
            return [_refuse(request_id, REFUSED, "Hermes' gateway takes no session from a TUI")]
        params.pop("cols", None)
        for name, value in self.options.items():
            params.setdefault(name, value)  # the TUI's own cwd wins over the launcher's
        if "client_env" not in accepted:
            params.pop("client_env", None)  # a gateway predating it runs the session with its own environment
        params["source"] = "tui"
        params["request_id"] = self.new_id()
        unsupported = sorted(name for name in params if name not in accepted)
        if unsupported:
            return [_refuse(request_id, PARAM_REJECTED,
                            f"Hermes' gateway does not take the launch options {', '.join(unsupported)}")]
        return [self._forward(request_id, "session.create", params)]

    def _resume(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        if "lazy" in params:
            return [_refuse(request_id, REFUSED, LAZY_WATCH_UNSUPPORTED, {"reason": "lazy_watch_unsupported"})]
        params.pop("cols", None)
        params["display_projection"] = True
        return [self._forward(request_id, "session.resume", params)]

    def _close(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        session_id = params.get("session_id")
        state = self._state(params)
        if state is None or not state.subscription_id:
            # This connection holds no view of it: nothing to leave, and nothing it asked can still be answered.
            return [*self._withdraw_session(session_id), _reply(request_id, {})]
        detach = {"session_id": session_id, "subscription_id": state.subscription_id, "end_reason": CLOSE_END_REASON}
        return [self._forward(request_id, "session.detach", detach)]

    def _withdraw_session(self, session_id: object) -> list[Action]:
        """Withdraw every prompt of a session this connection no longer views.

        The owner stops sending it that session's `.settled` events once it
        detaches, so a question left open here would wait behind the next
        session's, and a decline sent for it later would stop that session's turn.
        """
        withdrawn = [request_id for request_id, shown in self.shown.items() if shown.session_id == session_id]
        for request_id in withdrawn:
            del self.shown[request_id]
        return [_withdrawal(session_id, request_id) for request_id in withdrawn]

    def _submit(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        row = params.pop("truncate_before_row_id", None)
        truncating = params.pop("confirm_truncate", None) is not None or row is not None
        params["input_id"] = self.new_id()
        if not truncating:
            self._take_images(params)
            return [self._forward(request_id, "prompt.submit", params)]
        return [self._call("session.resume", {"session_id": params.get("session_id")},
                           lambda snapshot: self._rewind(request_id, row, params, snapshot))]

    def _take_images(self, params: dict[str, Any]) -> list[dict[str, str]]:
        """Move the session's queued images into this prompt, as the stdio entry sent its queue with the turn."""
        state = self._state(params)
        if state is None or not state.images:
            return []
        params["attachments"], state.images = state.images, []
        return params["attachments"]

    def _rewind(self, request_id: object, row: object, submit: dict[str, Any], snapshot: dict[str, Any]) -> list[Action]:
        """Cut the session before `row` at the revision just read (`session.mutate` rewind), then send the prompt.

        The queued images stay queued until the prompt goes, and come back to
        the queue if Hermes refuses it. A prompt refused after the cut says
        so (`data.rewound`), so the TUI does not report the history as kept.
        """
        result = snapshot.get("result")
        if not isinstance(result, dict):
            error = snapshot.get("error") if isinstance(snapshot.get("error"), dict) else {}
            return [_refuse(request_id, REFUSED, f"Hermes did not read the session to rewind it ({_reason(error)})")]
        self._note_view(result, snapshot=True)
        mutate = {
            "session_id": submit.get("session_id"), "request_id": self.new_id(),
            "expected_revision": result.get("revision"), "expected_generation": result.get("execution_generation"),
            "operation": "rewind", "payload": {"target_message_id": row},
        }

        def on_rewound(reply: dict[str, Any]) -> list[Action]:
            error = reply.get("error")
            if isinstance(error, dict):
                return [_refuse(request_id, REFUSED, f"Hermes did not rewind the session ({_reason(error)})")]
            images = self._take_images(submit)

            def on_submitted(answer: dict[str, Any]) -> list[Action]:
                refused = answer.get("error")
                if not isinstance(refused, dict):
                    return self._answered("prompt.submit", {**answer, "id": request_id})
                state = self._state(submit)
                if state is not None:
                    state.images = images + state.images
                return [_refuse(request_id, REFUSED, f"Hermes cut the session, then refused the prompt ({_reason(refused)})",
                                {"rewound": True})]

            return [self._call("prompt.submit", submit, on_submitted)]

        return [self._call("session.mutate", mutate, on_rewound)]

    def _steer(self, request_id: object, params: dict[str, Any], method: str = "session.steer") -> list[Action]:
        state = self._state(params)
        if state is None or not _whole(state.generation):
            return [_reply(request_id, {"status": "rejected"})]  # no turn known to steer: the TUI queues the text
        params["execution_generation"] = state.generation
        return [self._forward(request_id, method, params, translated=False)]

    def _redirect(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        return self._steer(request_id, params, "session.redirect")

    def _interrupt(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        state = self._state(params)
        if state is None or not _whole(state.generation):
            return [self._interrupt_read(request_id, params)]
        return [self._interrupt_at(request_id, params, state.generation, retry=True)]

    def _interrupt_at(self, request_id: object, params: dict[str, Any], generation: int, *, retry: bool) -> Action:
        """Stop the turn of `generation`; a stale one, the first time, is read afresh and sent once more."""

        def on_answer(reply: dict[str, Any]) -> list[Action]:
            error = reply.get("error")
            if retry and isinstance(error, dict) and _refusal(error) == STALE_GENERATION:
                return [self._interrupt_read(request_id, params)]
            return [(TO_CLIENT, {**reply, "id": request_id})]

        return self._call("session.interrupt", {**params, "execution_generation": generation}, on_answer)

    def _interrupt_read(self, request_id: object, params: dict[str, Any]) -> Action:
        """Read the generation the session runs, then stop that turn.

        Ink reports a stale stop instead of retrying it. The TUI only sends a
        stop while it shows a turn running, so here the read names the turn
        to stop. A read that finds no turn running answers the stop as done:
        the turn ended on its own, and nothing else is stopped.
        """
        session_id = params.get("session_id")

        def on_read(snapshot: dict[str, Any]) -> list[Action]:
            result = snapshot.get("result")
            if not isinstance(result, dict):
                error = snapshot.get("error") if isinstance(snapshot.get("error"), dict) else {}
                return [_refuse(request_id, REFUSED, f"Hermes did not read the session to interrupt it ({_reason(error)})")]
            self._note_view(result, snapshot=True)
            generation = result.get("execution_generation")
            if result.get("running") is not True or not _whole(generation):
                return [_reply(request_id, {"session_id": session_id, "execution_generation": generation,
                                            "running": False})]
            return [self._interrupt_at(request_id, params, generation, retry=False)]

        return self._call("session.resume", {"session_id": session_id}, on_read)

    def _config_set(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        """`config.set model` switches the session through the owner's `session.mutate model`; any other key passes.

        The revision and generation come from a fresh `session.resume`, as
        Ink reads them. The answer is the stdio entry's: `value` is the model
        the session now runs, or will at its next turn (`deferred`), and a
        guarded target (cost, data policy, a large context) is
        `confirm_required` with Hermes' message and no value, the switch not
        made; its token is kept, and the same switch sent again with
        `confirm_expensive_model` carries it, once, as Ink sends `confirm`. A
        refusal is the owner's own, its reason kept.
        """
        if params.get("key") != "model":
            return [self._forward(request_id, "config.set", params, translated=False)]
        session_id, value = params.get("session_id"), str(params.get("value") or "")
        payload = model_payload(value)
        if payload is None:
            return [_refuse(request_id, REFUSED, UNSUPPORTED_MODEL_OPTIONS, {"reason": UNSUPPORTED_MODEL_OPTIONS})]
        token = self.model_confirms.pop((session_id, value), None)
        if params.get("confirm_expensive_model") is True and token:
            payload["confirm"] = token

        def on_read(snapshot: dict[str, Any]) -> list[Action]:
            result = snapshot.get("result")
            if not isinstance(result, dict):
                return [(TO_CLIENT, {**snapshot, "id": request_id})]
            self._note_view(result, snapshot=True)
            mutate = {
                "session_id": session_id, "request_id": self.new_id(),
                "expected_revision": result.get("revision"), "expected_generation": result.get("execution_generation"),
                "operation": "model", "payload": payload,
            }
            return [self._call("session.mutate", mutate, on_mutated)]

        def on_mutated(reply: dict[str, Any]) -> list[Action]:
            result = reply.get("result")
            if not isinstance(result, dict):
                return [(TO_CLIENT, {**reply, "id": request_id})]
            if result.get("status") == "confirmation_required":
                if isinstance(result.get("confirm"), str) and result["confirm"]:
                    self.model_confirms[(session_id, value)] = result["confirm"]
                return [_reply(request_id, {"key": "model", "value": "", "confirm_required": True,
                                            "confirm_message": str(result.get("confirm_message") or "")})]
            self._note_generation(session_id, result.get("execution_generation"))
            provider = {"provider": result["provider"]} if isinstance(result.get("provider"), str) and result["provider"] else {}
            return [_reply(request_id, {"key": "model", "value": result.get("model") or "", **provider, "scope": "session",
                                        "deferred": result.get("status") == "deferred"})]

        return [self._call("session.resume", {"session_id": session_id}, on_read)]

    def _shell(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        if self.current:
            params.setdefault("session_id", self.current)  # the owner runs it in a session's workspace
        return [self._forward(request_id, "shell.exec", params, translated=False)]

    def _list(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        """Return a page of conversations, not background runs. Keep the gateway cursor and overflow here.

        An incremental page can be short or empty; its continuation carries the same live/stored merge forward, so
        duplicate lineages don't take another slot and an over-fetched owner page isn't discarded. Only a
        cursor-capable owner advertises that older history can be loaded. Exact-title lookup goes to Hermes.
        """
        if "page" in params:
            page = params["page"]
            more = self.list_pages.get(page) if isinstance(page, str) else None
            return more(request_id) if more else [_refuse(request_id, REFUSED, "Reopen the session list to load more")]
        if "title" in params:
            return [self._forward(request_id, "session.list", params, translated=False)]
        if self.contract is None:
            self.held.append({"jsonrpc": "2.0", "id": request_id, "method": "session.list", "params": params})
            return []
        requested = params.get("limit")
        limit = _PICKER_SOURCE_LIMIT
        if isinstance(requested, int) and not isinstance(requested, bool) and requested > 0:
            limit = requested
        asked: dict[str, Any] = {"limit": _PICKER_SOURCE_LIMIT}
        if "session-list-picker-v1" in self.capabilities:
            asked["picker"] = True
        paging = "session-list-cursor-v1" in self.capabilities
        stored_params = {**asked, "scope": "stored"}
        incremental = params.get("incremental") is True

        def collect(rid: object, previous: list[dict[str, Any]], emitted: set[str], visited: set[str],
                    cursor: str | None, page: str = "", *, first: bool = False) -> list[Action]:
            rows, cursors = previous.copy(), visited.copy()
            remaining = _PICKER_STORED_PAGE_BUDGET

            def advance(next_cursor: str | None, *, first: bool = False) -> list[Action]:
                nonlocal remaining
                kept = [row for row in _same_conversations(rows) if row.get("id") not in emitted]
                if (not incremental or remaining) and (first or (len(kept) < limit and next_cursor)):
                    remaining -= 1
                    query = dict(stored_params)
                    if next_cursor:
                        query["cursor"] = next_cursor
                        cursors.add(next_cursor)
                    return [self._call("session.list", query, on_stored)]
                batch = kept[:limit]
                result: dict[str, Any] = {"sessions": batch}
                if paging and (len(kept) > limit or next_cursor):
                    token = self.new_id()
                    sent = emitted | {row["id"] for row in batch}
                    self.list_pages[token] = lambda rid: collect(rid, rows, sent, cursors, next_cursor, token)
                    result["next_page"] = token
                # A timed-out client may retry after the owner's answer arrived. Replay that page instead of
                # restarting the scan or making the client reopen. Completed entries retain only their reply.
                if page in self.list_pages:
                    self.list_pages[page] = lambda retry: [_reply(retry, result)]
                if len(self.list_pages) > 8:
                    del self.list_pages[next(iter(self.list_pages))]
                return [_reply(rid, result)]

            def on_stored(stored: dict[str, Any]) -> list[Action]:
                result = stored.get("result")
                if not isinstance(result, dict):
                    return [(TO_CLIENT, {**stored, "id": rid})]
                rows.extend(row for row in result.get("sessions") or []
                            if isinstance(row, dict) and _picker_conversation(row))
                token = result.get("next_cursor") if paging else None
                return advance(token if isinstance(token, str) and token not in cursors else None)

            return advance(cursor, first=first)

        def on_live(live: dict[str, Any]) -> list[Action]:
            if not isinstance(live.get("result"), dict):
                return [(TO_CLIENT, {**live, "id": request_id})]
            rows = [row for row in live["result"].get("sessions") or []
                    if isinstance(row, dict) and _picker_conversation(row, live=True)]
            return collect(request_id, rows, set(), set(), None, first=True)

        return [self._call("session.list", asked, on_live)]

    def _rename(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        """`session.title` with a title is the owner's `session.mutate rename`, at the revision a `session.resume`
        reads and no generation (Ink's `mutateCanonical` sends a rename so), answered `{pending, title}` as the stdio
        entry answers it. One without a title (a read) passes."""
        if "title" not in params:
            return [self._forward(request_id, "session.title", params, translated=False)]
        title = params.get("title")

        def answer(result: dict[str, Any]) -> dict[str, Any]:
            return {"pending": False, "title": str(result.get("title") or title).strip()}

        return self._metadata_edit(request_id, params.get("session_id"), "rename", {"title": title}, answer)

    def _delete(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        """`session.delete` is the owner's `session.mutate delete` (the shared gateway has no `session.delete`), at
        the revision and generation a `session.resume` reads, answered `{deleted: <id>}` as the stdio entry answers."""
        session_id = params.get("session_id")
        discard = params.get("discard_lost_turn")
        if "discard_lost_turn" in params and (
            not isinstance(discard, dict) or not _whole(discard.get("execution_generation"))
            or not isinstance(session_id, str) or not session_id.strip()
        ):
            return [_refuse(request_id, REFUSED, "Delete needs the confirmed lost turn")]
        return self._metadata_edit(request_id, session_id, "delete", {}, lambda _result: {"deleted": session_id},
                                   discard=discard)

    def _project(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        """`session.project` is the owner's `session.mutate sidebar` membership edit, which leaves the folder alone.
        With `cwd` ("move folder too") an idle session is then moved by `session.mutate workspace`, re-read first."""
        session_id, project_id, cwd = params.get("session_id"), params.get("project_id"), params.get("cwd")
        if (not isinstance(session_id, str) or not session_id.strip() or not isinstance(project_id, str)
                or (project_id and not project_id.strip())
                or ("cwd" in params and (not project_id or not isinstance(cwd, str) or not cwd.strip()))):
            return [_refuse(request_id, REFUSED, "Project change needs a session and a project")]
        membership = ({"state": "assigned", "project_id": project_id} if project_id else {"state": "detached"})
        return self._metadata_edit(request_id, session_id, "sidebar", {"project_membership": membership},
                                   lambda _result: {"project_id": project_id},
                                   cwd=cwd)

    def _metadata_edit(self, request_id: object, session_id: object, operation: str, payload: dict[str, Any],
                       answer: Callable[[dict[str, Any]], dict[str, Any]], *,
                       discard: dict[str, Any] | None = None, cwd: str | None = None) -> list[Action]:
        """A rename, delete or project change of a session the picker lists, which this connection may not view.

        The `session.resume` that reads the revision (and, for a delete, the
        generation) attaches this connection as a viewer. That attachment is
        handed back with a plain `session.detach` (no end reason: one would
        run the owner's viewer close) once the edit is answered, unless this
        connection viewed the session already, as Ink's `useSessionDelete.ts`
        hands back a refused delete's, or a resume opened it while the edit
        waited (the owner reuses one subscription per viewer, so handing it
        back would cut the opened session's events). A deleted session leaves
        nothing to hand back, and a view of it here is forgotten.
        """

        views: dict[str, str] = {}

        def remember_view(result: dict[str, Any]) -> None:
            sid, subscription = result.get("session_id") or session_id, result.get("subscription_id")
            if isinstance(sid, str) and isinstance(subscription, str) and subscription and sid not in self.sessions:
                views[sid] = subscription

        def on_read(snapshot: dict[str, Any]) -> list[Action]:
            result = snapshot.get("result")
            if not isinstance(result, dict):
                return [(TO_CLIENT, {**snapshot, "id": request_id})]
            resolved = result.get("session_id") or session_id
            remember_view(result)

            def finish(said: Action, *, deleted: bool = False) -> list[Action]:
                if deleted:
                    if isinstance(resolved, str):
                        self.sessions.pop(resolved, None)
                    return [said]
                # Decide now, not at the read: a resume since may have adopted one of these subscriptions.
                release = [self._call("session.detach", {"session_id": sid, "subscription_id": sub}, lambda _gone: [])
                           for sid, sub in views.items()
                           if sid not in self.sessions or self.sessions[sid].subscription_id != sub]
                return [*release, said]

            def refused(message: str) -> list[Action]:
                return finish(_refuse(request_id, REFUSED, message))

            def mutate_at(read: dict[str, Any]) -> list[Action]:
                mutate = {"session_id": resolved if discard is not None or operation == "sidebar" else session_id,
                          "request_id": self.new_id(),
                          "expected_revision": read.get("revision"), "operation": operation, "payload": payload}
                if operation not in ("rename", "sidebar"):  # a metadata edit carries no generation fence (`mutateCanonical`)
                    mutate["expected_generation"] = read.get("execution_generation")

                def on_mutated(reply: dict[str, Any]) -> list[Action]:
                    done, error = reply.get("result"), reply.get("error")
                    if discard is not None:
                        if isinstance(error, dict):
                            return refused(f"Lost turn settled; Hermes refused deletion ({_reason(error)})")
                        deleted_ids = done.get("deleted_ids") if isinstance(done, dict) else None
                        if not isinstance(deleted_ids, list) or resolved not in deleted_ids:
                            return refused("Lost turn settled; Hermes did not confirm deletion")
                    elif operation == "delete" and isinstance(error, dict) and _refusal(error) == "unknown_execution":
                        lost = _picker_lost_turn(result)
                        if lost is not None:
                            data = error.get("data")
                            reply = {**reply, "error": {**error, "data": {
                                **(data if isinstance(data, dict) else {}), "lost_turn": lost,
                            }}}
                    if operation == "sidebar" and not isinstance(error, dict):
                        if (not isinstance(done, dict) or done.get("session_id") != resolved
                                or done.get("operation") != "sidebar" or not _whole(done.get("revision"))
                                or done.get("project_id") != answer(done)["project_id"]):
                            return refused("Hermes did not confirm the project change")
                        self._note_generation(resolved, done.get("execution_generation"))
                        if cwd is not None:
                            return [self._call("session.resume", {"session_id": resolved, "omit_messages": True},
                                               lambda snapshot: move(snapshot, done))]
                    if isinstance(done, dict):
                        return finish(_reply(request_id, answer(done)), deleted=operation == "delete")
                    return finish((TO_CLIENT, {**reply, "id": request_id}))

                return [self._call("session.mutate", mutate, on_mutated)]

            def move(snapshot: dict[str, Any], receipt: dict[str, Any]) -> list[Action]:
                fresh = snapshot.get("result")
                if not isinstance(fresh, dict):
                    return refused("Project set; folder not moved: could not read the session again")
                remember_view(fresh)
                # A fresh read is not consent to overwrite a later edit by another client.
                if (fresh.get("session_id") != resolved or fresh.get("revision") != receipt["revision"]
                        or not _whole(fresh.get("execution_generation"))
                        or fresh["execution_generation"] != receipt.get("execution_generation")):
                    return refused("Project set; folder not moved: the session changed")
                if fresh.get("running") is not False or fresh.get("pending") or fresh.get("prompts"):
                    return refused("Project set; folder not moved: work is pending")
                info = fresh.get("info")
                if isinstance(info, dict) and info.get("cwd") == cwd:  # the owner already repaired a missing folder
                    return finish(_reply(request_id, answer(receipt)))

                def moved(reply: dict[str, Any]) -> list[Action]:
                    error = reply.get("error")
                    if isinstance(error, dict):
                        return refused(f"Project set; folder not moved ({_reason(error)})")
                    done = reply.get("result")
                    if (not isinstance(done, dict) or done.get("session_id") != resolved
                            or done.get("operation") != "workspace" or not _whole(done.get("revision"))):
                        return refused("Project set; Hermes did not confirm the folder move")
                    self._note_generation(resolved, done.get("execution_generation"))
                    return finish(_reply(request_id, answer(receipt)))

                return [self._call("session.mutate", {
                    "session_id": resolved, "request_id": self.new_id(), "expected_revision": fresh["revision"],
                    "expected_generation": fresh.get("execution_generation"), "operation": "workspace",
                    "payload": {"cwd": cwd}}, moved)]

            if operation == "sidebar" and (not isinstance(result.get("session_id"), str) or not result["session_id"]
                                           or not _whole(result.get("revision"))):
                return refused("Hermes did not identify the session and revision")
            if cwd is not None and (result.get("running") is not False or result.get("pending")
                                    or result.get("prompts") or not _whole(result.get("execution_generation"))):
                return refused("Session not confirmed idle: nothing changed. Move the folder between turns")
            if operation == "delete" and self.current and self.current in (session_id, resolved):
                return refused("The session you are in is not deleted from here")
            if discard is None:
                return mutate_at(result)
            if discard != _picker_lost_turn(result) or not _whole(result.get("revision")):
                return refused("Lost turn changed or other work is pending; session kept. Check /queue")
            return self._discard_picker_turn(discard, remember_view, mutate_at, refused)

        read = {"session_id": session_id}
        if discard is not None or operation == "sidebar":
            read["omit_messages"] = True
        return [self._call("session.resume", read, on_read)]

    def _discard_picker_turn(
        self, lost: dict[str, Any], remember_view: Callable[[dict[str, Any]], None],
        delete_at: Callable[[dict[str, Any]], list[Action]], refused: Callable[[str], list[Action]],
    ) -> list[Action]:
        """Cancel only confirmed followers while the lost head pauses them; settle it last, then fence deletion."""
        sid, generation = lost["session_id"], lost["execution_generation"]
        head = {"session_id": sid, "admission_id": lost["admission_id"], "execution_generation": generation}
        read = {"session_id": sid, "omit_messages": True}

        def reread(response: dict[str, Any]) -> list[Action]:
            fresh = response.get("result")
            if not isinstance(fresh, dict):
                return refused("Lost turn settled; could not read the session again")
            remember_view(fresh)
            if (self.current == sid or fresh.get("session_id") != sid or fresh.get("running") is not False
                    or fresh.get("pending") != [] or not _whole(fresh.get("revision"))
                    or not _whole(fresh.get("execution_generation")) or fresh["execution_generation"] != generation):
                return refused("Lost turn settled; the session changed and was kept")
            return delete_at(fresh)

        def settled(reply: dict[str, Any]) -> list[Action]:
            receipt, error = reply.get("result"), reply.get("error")
            if isinstance(error, dict):
                return refused(f"Hermes did not settle the lost turn ({_reason(error)})")
            ref = receipt.get("ref") if isinstance(receipt, dict) else None
            if (not isinstance(receipt, dict) or not isinstance(ref, dict) or ref.get("session_id") != sid
                    or receipt.get("admission_id") != lost["admission_id"] or receipt.get("status") != "terminal"
                    or not _whole(receipt.get("execution_generation")) or receipt["execution_generation"] != generation):
                return refused("Hermes did not confirm the lost turn was settled; session kept")
            return [self._call("session.resume", read, reread)]

        def discard(remaining: list[str]) -> list[Action]:
            if not remaining:
                return [self._call("prompt.resolve_unknown", head, settled)]
            ticket, rest = remaining[-1], remaining[:-1]

            def checked(response: dict[str, Any]) -> list[Action]:
                fresh = response.get("result")
                if isinstance(fresh, dict):
                    remember_view(fresh)
                    expected = {**head, **({"queued_admission_ids": rest} if rest else {})}
                    if (self.current != sid and _whole(fresh.get("revision"))
                            and _picker_lost_turn(fresh) == expected):
                        return discard(rest)
                return refused("Session kept; pending work changed during cancellation. Check /queue")

            def cancelled(reply: dict[str, Any]) -> list[Action]:
                receipt = reply.get("result")
                ref = receipt.get("ref") if isinstance(receipt, dict) else None
                if (reply.get("error") is not None or not isinstance(receipt, dict) or not isinstance(ref, dict)
                        or ref.get("session_id") != sid or receipt.get("admission_id") != ticket
                        or receipt.get("status") != "terminal" or receipt.get("outcome") != "cancelled"
                        or receipt.get("execution_generation") is not None):
                    return refused("Session kept; queue cancellation not confirmed. Check /queue")
                return [self._call("session.resume", read, checked)]

            return [self._call("prompt.cancel", {"session_id": sid, "admission_id": ticket}, cancelled)]

        return discard(lost.get("queued_admission_ids", []))

    # ── the commands the owner runs through a verb of its own ──

    def _slash(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        """`slash.exec` as sent; the owner's `unsupported_command` for a command in SLASH_VERBS is answered by its verb.

        The command goes as typed first, so an owner that runs it there
        answers it itself. The answer is `slash.exec`'s: `exec` with the text
        to show, `send` with /retry's prompt, `prefill` with /undo's, and a
        refusal is the owner's own, its reason kept.
        """
        words = str(params.get("command") or "").strip().lstrip("/").split(None, 1)
        verb = SLASH_VERBS.get(words[0].lower()) if words else None
        if verb is None:
            return [self._forward(request_id, "slash.exec", params, translated=False)]
        arg = words[1].strip() if len(words) > 1 else ""
        session_id = params.get("session_id")

        def on_answer(reply: dict[str, Any]) -> list[Action]:
            error = reply.get("error")
            if not isinstance(error, dict) or _refusal(error) != UNSUPPORTED_COMMAND:
                return [(TO_CLIENT, {**reply, "id": request_id})]
            run = {
                "compress": self._compress, "branch": self._branch, "retry": self._turn_back, "undo": self._turn_back,
                "stop": self._stop, "bg": self._side, "btw": self._side, "rollback": self._rollback,
                "reload": self._reload_env, "reload-mcp": self._reload_mcp, "tools": self._tools,
                "plugins": self._plugins, "config": self._config,
            }[verb]
            return run(request_id, session_id, verb, arg, reply)

        return [self._call("slash.exec", params, on_answer)]

    def _owner(self, request_id: object, method: str, params: dict[str, Any],
               show: Callable[[dict[str, Any]], Action]) -> Action:
        """One owner call: its result answers the TUI through `show`, and its refusal is passed on as it came."""

        def then(reply: dict[str, Any]) -> list[Action]:
            result = reply.get("result")
            return [show(result)] if isinstance(result, dict) else [(TO_CLIENT, {**reply, "id": request_id})]

        return self._call(method, params, then)

    def _mutation(self, request_id: object, session_id: object, operation: str,
                  payload: Callable[[dict[str, Any]], dict[str, Any] | Action],
                  show: Callable[[dict[str, Any]], Action]) -> list[Action]:
        """`session.mutate <operation>` at the revision and generation a fresh `session.resume` reads, as Ink's
        `mutateCanonical` sends it. `payload` builds the edit from that read, or answers the TUI with nothing sent."""

        def on_read(snapshot: dict[str, Any]) -> list[Action]:
            result = snapshot.get("result")
            if not isinstance(result, dict):
                return [(TO_CLIENT, {**snapshot, "id": request_id})]
            self._note_view(result, snapshot=True)
            body = payload(result)
            if not isinstance(body, dict):
                return [body]
            mutate = {
                "session_id": session_id, "request_id": self.new_id(), "expected_revision": result.get("revision"),
                "expected_generation": result.get("execution_generation"), "operation": operation, "payload": body,
            }

            def shown(answer: dict[str, Any]) -> Action:
                self._note_generation(session_id, answer.get("execution_generation"))
                return show(answer)

            return [self._owner(request_id, "session.mutate", mutate, shown)]

        return [self._call("session.resume", {"session_id": session_id}, on_read)]

    def _compress(self, request_id: object, session_id: object, verb: str, arg: str, refusal: dict) -> list[Action]:
        """`/compress [here [N] | <focus> | --preview]`: the owner's `compress`, its raw argument as Ink sends it."""

        def show(result: dict[str, Any]) -> Action:
            if result.get("status") == "preview":
                lines = result.get("lines") if isinstance(result.get("lines"), list) else []
                return _output(request_id, "\n".join(str(line) for line in lines) or "Hermes sent no preview.")
            summary = result.get("summary") if isinstance(result.get("summary"), dict) else {}
            noop = result.get("status") == "noop" or summary.get("noop") is True
            headline = str(summary.get("headline") or ("Nothing to compress." if noop else "Context compressed."))
            notes = [f"  {line}" for line in (summary.get("token_line"), summary.get("note"))
                     if isinstance(line, str) and line]
            return _output(request_id, "\n".join([headline if noop else f"✓ {headline}", *notes]))

        return self._mutation(request_id, session_id, "compress", lambda _read: {"focus": arg} if arg else {}, show)

    def _branch(self, request_id: object, session_id: object, verb: str, arg: str, refusal: dict) -> list[Action]:
        """`/branch [title]`: the owner's `branch`; the answer names the new session, which the TUI then opens."""

        def show(result: dict[str, Any]) -> Action:
            child = result.get("branched_session_id")
            if not isinstance(child, str) or not child:
                return _output(request_id, "Hermes branched the session but named no new session.")
            return _reply(request_id, {"type": "exec", "output": f"⑂ Branched into session {child}.",
                                       "branched_session_id": child})

        return self._mutation(request_id, session_id, "branch", lambda _read: {"title": arg} if arg else {}, show)

    def _turn_back(self, request_id: object, session_id: object, verb: str, arg: str, refusal: dict) -> list[Action]:
        """`/retry` and `/undo [N]`: the owner's `rewind` to before the newest user turn (the Nth newest for /undo N),
        answered as the stdio entry answers them: /retry sends that turn's text again, /undo puts it in the composer."""
        nothing = _output(request_id, f"Nothing to {verb}: this session has no turn of yours to take back.")
        count = 1
        if verb == "undo" and arg:
            first = arg.split()[0]
            if not first.isdigit() or int(first) < 1:
                return [_output(request_id, f"/undo takes a number of turns: /undo or /undo N, not {first!r}.")]
            count = int(first)
        undone = [0]

        def target(read: dict[str, Any]) -> dict[str, Any] | Action:
            rows = read.get("stored_messages") or read.get("messages")
            turns = [row for row in rows if _user_turn(row)] if isinstance(rows, list) else []
            if not turns:
                return nothing
            undone[0] = min(count, len(turns))
            row = turns[-undone[0]]
            if verb == "retry":
                text = retry_text(row.get("content"))
                if text is None:
                    return _output(request_id, "/retry cannot send that turn again: it carries an image or an "
                                               "attachment. Send it again yourself, or /undo it to edit.")
                if not text:
                    return nothing
            return {"target_message_id": row["row_id"]}

        def show(result: dict[str, Any]) -> Action:
            removed = result.get("rewound_count")
            if not _whole(removed) or removed <= 0:
                return nothing
            message = result.get("target_message") if isinstance(result.get("target_message"), dict) else {}
            if verb == "retry":
                text = retry_text(message.get("content"))
                return _reply(request_id, {"type": "send", "message": text}) if text else nothing
            notice = (f"↶ Undid {_plural(undone[0], 'turn')} ({_plural(removed, 'message')}). "
                      "Edit and resubmit, or send a new message.")
            return _reply(request_id, {"type": "prefill", "message": _row_text(message.get("content")),
                                       "notice": notice})

        return self._mutation(request_id, session_id, "rewind", target, show)

    def _stop(self, request_id: object, session_id: object, verb: str, arg: str, refusal: dict) -> list[Action]:
        """`/stop`, as Ink's on a shared gateway: a running turn is interrupted first, then the background processes
        and delegations this session started are stopped (`process.stop`), never another chat's."""
        interrupted = [False]

        def show(result: dict[str, Any]) -> Action:
            killed, delegations = result.get("killed"), result.get("delegations")
            lines = ["Interrupted the running turn."] if interrupted[0] else []
            stopped = _plural(killed if _whole(killed) else 0, "background process", "background processes")
            lines.append(f"Stopped {stopped}.")
            if _whole(delegations) and delegations > 0:
                lines.append(f"Interrupted {_plural(delegations, 'background delegation')}.")
            return _output(request_id, "\n".join(lines))

        def stop() -> Action:
            return self._owner(request_id, "process.stop", {"session_id": session_id}, show)

        def on_read(snapshot: dict[str, Any]) -> list[Action]:
            result = snapshot.get("result")
            if not isinstance(result, dict):
                return [stop()]  # no turn known to interrupt; the processes are still the session's to stop
            self._note_view(result, snapshot=True)
            generation = result.get("execution_generation")
            if result.get("running") is not True or not _whole(generation):
                return [stop()]

            def on_interrupted(reply: dict[str, Any]) -> list[Action]:
                # Ink's `interruptTurn`: a handle already settled, or moved to another turn, stopped nothing.
                answer = reply.get("result") if isinstance(reply.get("result"), dict) else {}
                interrupted[0] = (answer.get("execution_state") == "running"
                                  and answer.get("execution_generation") == generation)
                return [stop()]

            return [self._call("session.interrupt", {"session_id": session_id, "execution_generation": generation},
                               on_interrupted)]

        return [self._call("session.resume", {"session_id": session_id}, on_read)]

    def _side(self, request_id: object, session_id: object, verb: str, arg: str, refusal: dict) -> list[Action]:
        """`/bg <prompt>` and `/btw <question>`: a side agent the owner runs detached; its answer arrives later as
        `background.complete` / `btw.complete`, which the TUI shows."""
        if not arg:
            usage = "/bg <prompt>: run a prompt on a fresh agent in the background" if verb == "bg" else (
                "/btw <question>: ask a side question about this conversation")
            return [_output(request_id, f"usage: {usage}.")]

        def show(result: dict[str, Any]) -> Action:
            task = str(result.get("task_id") or "")
            said = (f"Running in the background as {task}; its answer appears here." if verb == "bg"
                    else f"Asking on the side as {task}; the answer appears here.")
            # `task_id`: the TUI tells the person when they leave the session before its answer arrives.
            return _reply(request_id, {"type": "exec", "output": said, "task_id": task})

        method = "prompt.background" if verb == "bg" else "prompt.btw"
        return [self._owner(request_id, method, {"session_id": session_id, "text": arg}, show)]

    def _rollback(self, request_id: object, session_id: object, verb: str, arg: str, refusal: dict) -> list[Action]:
        """`/rollback [list] | diff <n|hash> | <n|hash> [file] [--all]`: the owner's `rollback.*` over this session's
        checkpoints, parsed as Ink parses it."""
        words = arg.split()
        first = words[0].lower() if words else ""
        base = {"session_id": session_id}
        if first in ("", "list", "ls"):
            return [self._owner(request_id, "rollback.list", base,
                                lambda result: _output(request_id, _checkpoints(result)))]
        if first == "diff":
            if len(words) < 2:
                return [_output(request_id, "usage: /rollback diff <n|hash>.")]

            def diff(result: dict[str, Any]) -> Action:
                text = "\n\n".join(part for part in (str(result.get("stat") or "").strip(),
                                                     str(result.get("diff") or "").strip()) if part)
                return _output(request_id, text or "No changes since that checkpoint.")

            return [self._owner(request_id, "rollback.diff", {**base, "hash": words[1]}, diff)]
        flags = {word for word in words[1:] if word.lower() in ("--all", "--force")}
        file_path = " ".join(word for word in words[1:] if word not in flags)
        restore = {**base, "hash": words[0], **({"file_path": file_path} if file_path else {}),
                   **({"all": True} if flags and not file_path else {})}

        def restored(result: dict[str, Any]) -> Action:
            if result.get("success") is not True:
                reason = result.get("error") or result.get("message") or "no reason given"
                return _output(request_id, f"Rollback failed: {reason}.")
            detail = result.get("reason") or result.get("message") or result.get("restored_to") or "restored"
            lines = [f"↶ Restored {file_path or 'the workspace'}: {detail}"]
            for key, said in (("skipped_user_edits", "Kept your own edits to"),
                              ("skipped_oversize", "Kept, too large:"), ("failed_deletes", "Could not delete")):
                paths = [str(path) for path in result.get(key) or []]
                if paths:
                    more = f" and {len(paths) - 5} more" if len(paths) > 5 else ""
                    lines.append(f"{said} {', '.join(paths[:5])}{more}.")
            removed = result.get("history_removed")
            if _whole(removed) and removed > 0:
                lines.append(f"The last turn went with it ({_plural(removed, 'message')}).")
            return _output(request_id, "\n".join(lines))

        return [self._owner(request_id, "rollback.restore", restore, restored)]

    def _reload_env(self, request_id: object, session_id: object, verb: str, arg: str, refusal: dict) -> list[Action]:
        """`/reload`: the owner re-reads the profile's `.env` (`reload.env`)."""

        def show(result: dict[str, Any]) -> Action:
            updated = result.get("updated")
            changed = _plural(updated if _whole(updated) else 0, "variable")
            return _output(request_id, f"Reloaded .env: {changed} changed.")

        return [self._owner(request_id, "reload.env", {"session_id": session_id}, show)]

    def _reload_mcp(self, request_id: object, session_id: object, verb: str, arg: str, refusal: dict) -> list[Action]:
        """`/reload-mcp [now]`: the owner reconciles the profile's MCP servers (`reload.mcp`), which reaches every chat
        of the profile, so bare it only says so, as the owner answers an unconfirmed reload."""
        confirm = arg.lower() in RELOAD_MCP_CONFIRM_WORDS

        def show(result: dict[str, Any]) -> Action:
            message = str(result.get("message") or "")
            if result.get("status") == "confirm_required":
                return _output(request_id, f"{message or 'Reloading MCP refreshes every chat.'} "
                                           "/reload-mcp now reloads them.")
            return _output(request_id, message or "MCP servers reloaded.")

        params = {"session_id": session_id, **({"confirm": True} if confirm else {})}
        return [self._owner(request_id, "reload.mcp", params, show)]

    def _tools(self, request_id: object, session_id: object, verb: str, arg: str, refusal: dict) -> list[Action]:
        """`/tools`: this session's tools by toolset (`tools.show`). Its toolsets were fixed when it started on the
        shared gateway, so `enable` and `disable` change nothing there, and are refused in words, as Ink does."""
        sub = arg.split()[0].lower() if arg.split() else ""
        if sub in ("enable", "disable"):
            return [_output(request_id, f"/tools {sub} cannot change this session's tools: Hermes' shared gateway "
                                        "fixed them when the session started. `hermes tools` sets them for new "
                                        "sessions.")]

        def show(result: dict[str, Any]) -> Action:
            lines: list[str] = []
            for section in result.get("sections") or []:
                tools = section.get("tools") if isinstance(section, dict) else None
                if not tools:
                    continue
                lines.append(f"[{section.get('name')}]")
                lines += [f"  {tool.get('name')} - {tool.get('description') or ''}".rstrip(" -")
                          for tool in tools if isinstance(tool, dict)]
            total = result.get("total")
            lines.append(f"Total: {_plural(total if _whole(total) else 0, 'tool')}")
            return _output(request_id, "\n".join(lines) if len(lines) > 1 else "This session has no tools.")

        return [self._owner(request_id, "tools.show", {"session_id": session_id}, show)]

    def _plugins(self, request_id: object, session_id: object, verb: str, arg: str, refusal: dict) -> list[Action]:
        """Bare `/plugins` (or `list`): the profile's plugins as the gateway loaded them (`plugins.list`). Changing
        one is `hermes plugins` in a terminal: that form keeps the owner's refusal."""
        if arg.lower() not in ("", "list", "ls"):
            return [(TO_CLIENT, {**refusal, "id": request_id})]

        def show(result: dict[str, Any]) -> Action:
            lines = []
            for plugin in result.get("plugins") or []:
                if not isinstance(plugin, dict):
                    continue
                version = f" {plugin.get('version')}" if plugin.get("version") else ""
                state = "enabled" if plugin.get("enabled") else "disabled"
                counts = ", ".join(_plural(plugin.get(kind) if _whole(plugin.get(kind)) else 0, kind.rstrip("s"))
                                   for kind in ("tools", "hooks", "commands"))
                error = f" — error: {plugin.get('error')}" if plugin.get("error") else ""
                lines.append(f"{plugin.get('name')}{version} ({state}; {counts}){error}")
            return _output(request_id, "\n".join(lines) or "No plugins loaded.")

        return [self._owner(request_id, "plugins.list", {}, show)]

    def _config(self, request_id: object, session_id: object, verb: str, arg: str, refusal: dict) -> list[Action]:
        """`/config`: the presentation settings the owner serves for this session (`config.get full`: display,
        approvals, voice), never the provider or MCP settings, which can hold secrets; `hermes config` shows those."""

        def show(result: dict[str, Any]) -> Action:
            return _output(request_id, "\n".join(config_lines(result.get("config"))) or "{}")

        return [self._owner(request_id, "config.get", {"key": "full", "session_id": session_id}, show)]

    # ── images ──

    def _cwd(self, params: Mapping[str, Any]) -> str:
        """The workspace a relative image path is read against: the session's, else the launch's."""
        state = self._state(params)
        return (state.cwd if state is not None else "") or self.cwd

    def _attach(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        try:
            image = self.files.image(str(params.get("path") or ""), self._cwd(params))
        except ValueError as error:
            return [_refuse(request_id, NOT_FOUND, str(error))]
        return [self._stage(request_id, params.get("session_id"), image, lambda staged: {
            "attached": True, "remainder": image.remainder,
            "text": image.remainder or f"[User attached image: {image.path.name}]", **staged})]

    def _attach_bytes(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        """The bytes the TUI keeps for an image, passed to the owner's `image.attach_bytes` as they came (the owner
        decodes and checks them) and queued for the session's next prompt, as `image.attach` stages a file."""
        content = str(params.get("content_base64") or "")
        if not content:
            return [_refuse(request_id, NOT_FOUND, "the image is empty")]
        name = Path(str(params.get("filename") or "image")).name
        stage = {"session_id": params.get("session_id"), "filename": name, "content_base64": content}
        return [self._stage_bytes(request_id, stage, name, "", lambda staged: {"attached": True, **staged})]

    def _drop(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        image = self.files.dropped_image(str(params.get("text") or ""), self._cwd(params))
        if image is None:
            return [_reply(request_id, {"matched": False})]
        return [self._stage(request_id, params.get("session_id"), image, lambda staged: {
            "matched": True, "is_image": True,
            "text": image.remainder or f"[User attached image: {image.path.name}]", **staged})]

    def _paste(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        state = self._state(params)
        if state is None:
            return [_refuse(request_id, REFUSED, "no session to attach the image to")]
        try:
            saved = self.files.clipboard()
        except ValueError as error:
            return [_refuse(request_id, REFUSED, str(error))]
        if saved is None:
            return [_reply(request_id, {"attached": False, "message": "No image found in clipboard"})]
        path, mime = saved
        state.images.append({"path": str(path), "mime": mime})
        return [_reply(request_id, {"attached": True, "path": str(path), "name": path.name, "count": len(state.images)})]

    def _stage(self, request_id: object, session_id: object, image: LocalImage,
               answer: Callable[[dict[str, Any]], dict[str, Any]]) -> Action:
        """Hand the image's bytes to the owner's staging (`image.attach_bytes`), then queue its staged path."""
        stage = {"session_id": session_id, "filename": image.path.name,
                 "content_base64": base64.b64encode(image.data).decode("ascii")}
        return self._stage_bytes(request_id, stage, image.path.name, image.mime, answer)

    def _stage_bytes(self, request_id: object, stage: dict[str, Any], name: str, mime: str,
                     answer: Callable[[dict[str, Any]], dict[str, Any]]) -> Action:
        """`image.attach_bytes` to the owner with `stage`; its staged path is queued, typed `mime`, or else the type its
        file name says (the owner names the file by the type it found)."""
        session_id = stage.get("session_id")

        def on_staged(reply: dict[str, Any]) -> list[Action]:
            result = reply.get("result")
            state = self.sessions.get(session_id) if isinstance(session_id, str) else None
            if not isinstance(result, dict) or not isinstance(result.get("path"), str) or state is None:
                error = reply.get("error") if isinstance(reply.get("error"), dict) else {}
                return [_refuse(request_id, REFUSED, f"Hermes did not stage the image ({_reason(error)})")]
            path = result["path"]
            kind = str(result.get("mime") or mime or IMAGE_SUFFIX_MIMES.get(Path(path).suffix.lower(), "image/png"))
            state.images.append({"path": path, "mime": kind})
            staged = {"path": path, "name": name, "count": len(state.images)}
            return [_reply(request_id, answer(staged))]

        return self._call("image.attach_bytes", stage, on_staged)

    def _detach_image(self, request_id: object, params: dict[str, Any]) -> list[Action]:
        state = self._state(params)
        images = state.images if state is not None else []
        kept = [image for image in images if image["path"] != params.get("path")]
        if state is not None:
            state.images = kept
        return [_reply(request_id, {"detached": len(kept) != len(images), "count": len(kept)})]

    def _answer_shown(self, shown: _Shown, frame: dict[str, Any]) -> list[Action]:
        """The TUI's answer to an approval or clarify that the owner asked as an event."""
        result = frame.get("result") if isinstance(frame.get("result"), dict) else {}
        base = {"session_id": shown.session_id, "execution_generation": shown.generation, "prompt_id": shown.prompt_id}
        if shown.kind == "approval":
            choice = result.get("choice")
            method, params = "approval.respond", {**base, "choice": choice if choice in APPROVAL_CHOICES else "deny"}
        else:
            answers = result.get("answers")
            answer = answers.get(shown.prompt_id) if isinstance(answers, dict) else None
            # An empty answer is the owner's skip, which a cancel and a skipped question both are.
            method, params = "clarify.respond", {**base, "answer": answer if isinstance(answer, str) else ""}

        def on_answered(reply: dict[str, Any]) -> list[Action]:
            error = reply.get("error")
            if not isinstance(error, dict):
                return []
            return [(TO_CLIENT, _event("notification.show", shown.session_id, {
                "text": f"Hermes did not take that answer ({_reason(error)}).", "level": "error", "kind": "ttl",
                "ttl_ms": ANSWER_NOTICE_TTL_MS, "key": ANSWER_NOTICE_KEY,
            }))]

        return [self._call(method, params, on_answered)]

    # ── the owner's frames ──

    def from_owner(self, frame: dict[str, Any]) -> list[Action]:
        method = frame.get("method")
        request_id = frame.get("id")
        if method == "event":
            return self._event(frame)
        if method is not None:
            return [(TO_CLIENT, frame)]  # a server request the TUI answers itself
        if isinstance(request_id, str) and request_id in self.own:
            return self.own.pop(request_id)(frame)
        method = self.calls.pop(request_id, None)
        if method is None:
            return [(TO_CLIENT, frame)]
        return self._answered(method, frame)

    def _answered(self, method: str, frame: dict[str, Any]) -> list[Action]:
        """The owner's answer to a TUI call this adapter translated, as the TUI reads it."""
        result = frame.get("result")
        if not isinstance(result, dict):
            return [(TO_CLIENT, frame)]
        if method in ("session.create", "session.resume"):
            return self._opened(method, frame, result)
        if method == "session.detach":
            return [*self._forget_view(result), _reply(frame.get("id"), {})]
        if method == "prompt.submit" and isinstance(result.get("ref"), dict):
            self._note_generation(result["ref"].get("session_id"), result.get("execution_generation"))
        return [(TO_CLIENT, frame)]

    def _opened(self, method: str, frame: dict[str, Any], result: dict[str, Any]) -> list[Action]:
        session_id = result.get("session_id")
        self._note_view(result, snapshot=True)
        previous = self.current
        if isinstance(session_id, str) and session_id:
            self.current = session_id
        answer = {**frame, "result": snapshot_result(result)}
        asked = [self._ask(session_id, prompt) for prompt in result.get("prompts") or []
                 if isinstance(session_id, str) and isinstance(prompt, dict)]
        actions: list[Action] = [(TO_CLIENT, answer), *(request for request in asked if request is not None)]
        if method == "session.create" and self.tool_progress and isinstance(session_id, str):
            pin = {"key": "verbose", "session_id": session_id, "value": self.tool_progress}

            def on_pinned(reply: dict[str, Any]) -> list[Action]:
                if not isinstance(reply.get("error"), dict):
                    return actions
                # The create is refused, so the session it made must not stay open on the shared gateway, stay the
                # one `shell.exec` runs in, or keep a question open in the TUI.
                reason = _reason(reply["error"])
                state = self.sessions.pop(session_id, None)
                if self.current == session_id:
                    self.current = previous
                leave = {"session_id": session_id, "subscription_id": state.subscription_id if state else "",
                         "end_reason": CLOSE_END_REASON}
                return [*self._withdraw_session(session_id), self._call("session.detach", leave, lambda _answer: []),
                        _refuse(frame.get("id"), REFUSED, f"Hermes did not take the launch's tool progress ({reason})")]

            return [self._call("config.set", pin, on_pinned)]  # before the TUI can send its first prompt
        return actions

    def _note_view(self, result: dict[str, Any], *, snapshot: bool = False) -> None:
        """A create or resume snapshot: the connection's view of that session, its epoch and the generation it runs.

        Only a snapshot replaces the epoch and the generation, as in Ink; events and receipts only move it on.
        """
        session_id = result.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            return
        state = self.sessions.setdefault(session_id, _Session())
        if isinstance(result.get("subscription_id"), str):
            state.subscription_id = result["subscription_id"]
        if snapshot and _whole(result.get("execution_generation")):
            state.generation = result["execution_generation"]
        if snapshot and _whole(result.get("authority_epoch")):
            state.epoch = result["authority_epoch"]
        info = result.get("info")
        if isinstance(info, dict) and isinstance(info.get("cwd"), str) and info["cwd"]:
            state.cwd = info["cwd"]

    def _forget_view(self, result: dict[str, Any]) -> list[Action]:
        """A detach answer: the view is gone, and with it every prompt of that session still open here."""
        session_id = result.get("session_id")
        if not isinstance(session_id, str):
            return []
        state = self.sessions.get(session_id)
        if result.get("detached") is True and state is not None and state.subscription_id == result.get("subscription_id"):
            del self.sessions[session_id]
        return self._withdraw_session(session_id)

    def _note_generation(self, session_id: object, generation: object) -> None:
        state = self.sessions.get(session_id) if isinstance(session_id, str) else None
        if state is not None and _whole(generation) and (not _whole(state.generation) or generation > state.generation):
            state.generation = generation

    def _stale(self, session_id: object, kind: object, params: Mapping[str, Any], payload: Mapping[str, Any]) -> bool:
        """Whether a lifecycle event belongs to a generation or owner epoch this session has moved past.

        Ink's `fenceLifecycleEvent`: a late `message.complete` or `error`
        from an interrupted turn must not end the turn that replaced it. An
        `error` with no stamp (a build or call failure) is never fenced, nor
        is an event whose generation is unstamped (Ink drops that too; here
        the TUI still sees it, which keeps an owner that stamps less working).
        """
        if kind not in LIFECYCLE_EVENTS:
            return False
        state = self.sessions.get(session_id) if isinstance(session_id, str) else None
        generation = params.get("execution_generation", payload.get("execution_generation"))
        epoch = params.get("authority_epoch", payload.get("authority_epoch"))
        if state is None:
            return False
        if _whole(epoch) and _whole(state.epoch) and epoch != state.epoch:
            return True
        return _whole(generation) and _whole(state.generation) and generation < state.generation

    def _state(self, params: Mapping[str, Any]) -> _Session | None:
        session_id = params.get("session_id")
        return self.sessions.get(session_id) if isinstance(session_id, str) else None

    def _event(self, frame: dict[str, Any]) -> list[Action]:
        raw_params = frame.get("params")
        params = raw_params if isinstance(raw_params, dict) else {}
        kind = params.get("type")
        session_id = params.get("session_id")
        raw_payload = params.get("payload")
        payload = raw_payload if isinstance(raw_payload, dict) else {}
        generation = params.get("execution_generation", payload.get("execution_generation"))
        # Settling a queue row emits a completion with its admission id but no turn generation
        # (`SessionAuthority._settle_cancelled`). The pending fanout already retired the row; the
        # completion must not end the turn running ahead of it.
        if (kind == "message.complete" and not _whole(generation) and isinstance(payload.get("admission_id"), str)
                and payload.get("outcome") in ("cancelled", "steered")):
            return []
        if self._stale(session_id, kind, params, payload):
            return []
        self._note_generation(session_id, generation)
        if kind in ("approval.request", "clarify.request") and isinstance(session_id, str):
            request = self._ask(session_id, {**payload, "kind": kind.split(".")[0]})
            return [request] if request is not None else []
        if kind in ("approval.settled", "clarify.settled"):
            withdrawn = [
                request_id for request_id, shown in self.shown.items()
                if shown.prompt_id == payload.get("prompt_id") and shown.session_id == session_id
            ]
            for request_id in withdrawn:
                del self.shown[request_id]
            return [_withdrawal(session_id, request_id) for request_id in withdrawn]
        return [(TO_CLIENT, frame)]

    def _ask(self, session_id: str, prompt: dict[str, Any]) -> Action | None:
        """An owner prompt as the server request the stdio entry sent for it; None for one already asked."""
        kind, prompt_id = prompt.get("kind"), prompt.get("prompt_id")
        if kind not in ("approval", "clarify") or not isinstance(prompt_id, str) or not prompt_id:
            return None
        request_id = f"omh-{kind}-{prompt_id}"
        if request_id in self.shown:
            return None
        self.shown[request_id] = _Shown(kind, session_id, prompt_id, prompt.get("execution_generation"))
        if kind == "approval":
            params = {"session_id": session_id, "request_id": prompt_id, "command": prompt.get("command") or "",
                      "description": prompt.get("description") or "", "choices": prompt.get("choices") or []}
        else:
            question = {"qid": prompt_id, "question": prompt.get("question") or "",
                        "choices": prompt.get("choices") or None, "multi_select": prompt.get("multi_select") is True}
            params = {"session_id": session_id, "questions": [question]}
        return TO_CLIENT, {"jsonrpc": "2.0", "id": request_id, "method": kind, "params": params}

    def _call(self, method: str, params: dict[str, Any], then: Callable[[dict[str, Any]], list[Action]]) -> Action:
        self._serial += 1
        request_id = f"omh-attach-{self._serial}"
        self.own[request_id] = then
        return TO_OWNER, {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}

    def waiting(self) -> bool:
        """Whether a call sent to the owner still waits for its answer."""
        return bool(self.own or self.calls)


# ── reaching the owner ──


@dataclass(frozen=True)
class AttachApi:
    """The parts of a Hermes install the attach needs; `attach_api` finds them or says there are none."""

    grant: Callable[[], tuple[str, list[str]]]
    dial: Callable[..., Any]  # `websockets.asyncio.client.connect`
    protocol: str
    errors: tuple[type[Exception], ...]  # the WebSocket client's own failures (a refused upgrade, a bad URI)


def attach_api() -> AttachApi | None:
    """This Hermes' shared-gateway attach, or None when it has only the stdio entry.

    Decided by what imports, never by what a refusal said: the functions
    Hermes' own Ink bootstrap calls, and the WebSocket client Hermes ships.
    """
    try:
        from hermes_cli.gateway_client import GATEWAY_WS_PROTOCOL, gateway_ws_target
        from hermes_cli.gateway_runtime import attachable, control_home_for, ensure_gateway_runtime
        from hermes_cli.gateway_runtime_discovery import connect_private
        from hermes_constants import get_hermes_home
        from websockets.asyncio.client import connect
        from websockets.exceptions import WebSocketException
    except ImportError:
        return None

    def grant() -> tuple[str, list[str]]:
        """`gateway_bootstrap.bootstrap(start=True)`: ensure the owner, mint a session ticket, name the socket."""
        home = get_hermes_home().resolve()
        if WINDOWS:
            try:
                from hermes_cli.gateway_runtime_attach import TicketUnavailable, attach_gateway
            except ImportError as error:  # Hermes 0.22.x: the attach API, but not Hermes' own attach (0.23.1)
                raise RuntimeError(f"this Hermes cannot attach on Windows: {error}") from error
            try:
                attached = attach_gateway(home, start=True, timeout=ENSURE_TIMEOUT_SECONDS)
            except TicketUnavailable as error:  # attachable, then no ticket: a pipe not answering yet is waited for
                if error.reason in NOT_READY_TICKET_REASONS:
                    raise GatewayNotReady(f"Hermes' gateway did not answer its control pipe yet ({error})") from error
                raise
            if attached.ticket is None:
                raise not_attachable(attached.receipt)
            url, protocols = gateway_ws_target(attached.receipt.endpoint, attached.ticket)
            return url, list(protocols)
        receipt = ensure_gateway_runtime(home, timeout=ENSURE_TIMEOUT_SECONDS, idle_exit=True)
        if not attachable(receipt):
            raise not_attachable(receipt)
        endpoint = receipt.endpoint
        request = json.dumps({"protocol": 1, "id": 1, "verb": "session-ticket", "params": {
            "profile_id": endpoint.profile_id, "instance_id": endpoint.instance_id,
            "purpose": "interactive"}}).encode() + b"\n"
        # POSIX only: the gateway's control endpoint is a Unix-domain socket.
        with connect_private(control_home_for(home, endpoint), TICKET_TIMEOUT_SECONDS) as peer:
            peer.sendall(request)
            with peer.makefile("rb") as stream:
                raw = stream.readline(65537)
        if not raw:  # the control socket closed without an answer: a gateway going down or not up yet
            raise GatewayNotReady("Hermes' gateway closed its control socket without answering")
        answer = json.loads(raw)
        granted = answer.get("result") if isinstance(answer, dict) else None
        if (not isinstance(granted, dict) or answer.get("ok") is not True or answer.get("id") != 1
                or granted.get("instance_id") != endpoint.instance_id
                or granted.get("profile_id") != endpoint.profile_id
                or not isinstance(granted.get("ticket"), str)):
            raise RuntimeError("Hermes' gateway refused the session ticket")
        url, protocols = gateway_ws_target(endpoint, granted["ticket"])
        return url, list(protocols)

    return AttachApi(grant=grant, dial=connect, protocol=GATEWAY_WS_PROTOCOL, errors=(WebSocketException,))


class GatewayNotReady(RuntimeError):
    """Hermes says the gateway is starting or draining, or cannot be asked yet: worth waiting for."""


def not_attachable(receipt: object) -> RuntimeError:
    """The error for a receipt with no owner to attach: `GatewayNotReady` when it is worth waiting for."""
    if (getattr(receipt, "state", None) in NOT_READY_STATES
            or getattr(receipt, "reason_code", None) in NOT_READY_REASONS):
        return GatewayNotReady(failure_message(receipt))
    return RuntimeError(failure_message(receipt))


def failure_message(receipt: object) -> str:
    """Why there is no owner to attach, worded as Hermes' own bootstrap words it."""
    state = getattr(receipt, "state", "unavailable")
    head = f"gateway {state}: {getattr(receipt, 'reason_code', None) or 'not ready'}"
    detail = getattr(receipt, "detail", None)
    lines = [line.strip() for line in str(detail or "").splitlines() if line.strip()]
    return "\n".join([head, *lines])


# ── the relay ──


def _frames(text: str) -> Iterable[dict[str, Any] | str]:
    """Each non-empty line of a WebSocket message, parsed; a line that is not a JSON object stays text."""
    # Split on LF only: str.splitlines() also breaks on U+2028, U+2029, U+0085 and other Unicode line
    # separators that valid JSON strings may hold unescaped (#3221).
    for line in text.split("\n"):
        line = line.strip(" \t\r")
        if not line:
            continue
        try:
            frame = json.loads(line)
        except (ValueError, RecursionError):
            yield line
            continue
        yield frame if isinstance(frame, dict) else line


def _start_stdin_reader(loop: asyncio.AbstractEventLoop, lines: asyncio.Queue[bytes | None]) -> None:
    """Read the TUI's lines on a thread; end of input arrives as None.

    It reads the descriptor, not `sys.stdin.buffer`: a thread blocked in the buffer's read holds the buffer's
    lock, and when the relay ends first, interpreter finalization closes stdin on the main thread, waits a second
    for that lock and aborts the process (`_enter_buffered_busy`, #2327). A read of the descriptor holds no lock.
    """
    descriptor = sys.stdin.fileno()

    def read() -> None:
        held: list[bytes] = []  # the line read so far, in pieces, so a long line (a pasted image) is joined once
        while chunk := os.read(descriptor, STDIN_READ_BYTES):
            *ended, rest = chunk.split(b"\n")
            for piece in ended:
                loop.call_soon_threadsafe(lines.put_nowait, b"".join((*held, piece)))
                held = []
            held.append(rest)
        if any(held):  # a last line with no newline, as iterating the buffer yields it
            loop.call_soon_threadsafe(lines.put_nowait, b"".join(held))
        loop.call_soon_threadsafe(lines.put_nowait, None)

    threading.Thread(target=read, name="omh-attach-stdin", daemon=True).start()


def _write_client(frame: dict[str, Any] | str) -> None:
    text = frame if isinstance(frame, str) else json.dumps(frame)
    sys.stdout.buffer.write(text.encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


async def relay(api: AttachApi, url: str, protocols: list[str], adapter: Adapter) -> int:
    """Relay the TUI's stdio and the owner's WebSocket through `adapter` until either side ends.

    0 when the TUI closed its input (the person left); 1 when the owner's side
    ended first, which the TUI reads as a dropped connection to a gateway that
    may still run the turn: it resumes the session over a new one.
    """
    # No keepalive ping, as Hermes' own loopback policy (`hermes_cli/web_server.py`): the gateway answers a ping on its
    # event loop, which a busy worker can hold for minutes, and websockets' default (20 s + 20 s) then closes a healthy
    # connection while the turn runs on. A gateway that dies closes the loopback socket itself.
    async with api.dial(url, subprotocols=protocols, open_timeout=OPEN_TIMEOUT_SECONDS,
                           max_size=None, proxy=None, ping_interval=None) as socket:
        if socket.subprotocol != api.protocol:
            _say(f"Hermes' gateway answered with protocol {socket.subprotocol!r}, not {api.protocol!r}")
            return 1

        async def send(actions: list[Action]) -> None:
            for target, frame in actions:
                if target == TO_CLIENT:
                    _write_client(frame)
                else:
                    await socket.send(json.dumps(frame))

        await send(adapter.describe())
        lines: asyncio.Queue[bytes | None] = asyncio.Queue()
        _start_stdin_reader(asyncio.get_running_loop(), lines)

        async def from_owner() -> None:
            async for message in socket:
                text = message.decode("utf-8", "replace") if isinstance(message, bytes) else message
                for frame in _frames(text):
                    if isinstance(frame, str):
                        _write_client(frame)  # the TUI reports what it cannot read
                    else:
                        await send(adapter.from_owner(frame))

        async def from_client() -> None:
            while (raw := await lines.get()) is not None:
                try:
                    frame = json.loads(raw)
                except (ValueError, RecursionError):
                    continue
                if isinstance(frame, dict):
                    await send(adapter.from_client(frame))

        owner = asyncio.create_task(from_owner())
        client = asyncio.create_task(from_client())
        done, _ = await asyncio.wait({owner, client}, return_when=asyncio.FIRST_COMPLETED)
        if client in done and client.exception() is None:
            # The TUI is leaving: the answers it still waits for (the last session's detach, which carries its
            # close stamp) may arrive, then the socket closes. The TUI terminates a child still running after its
            # close grace, so the drain does not end on that SIGTERM; it ends at DRAIN_SECONDS, inside the TUI's
            # terminate grace, before the kill.
            loop = asyncio.get_running_loop()
            try:
                loop.add_signal_handler(signal.SIGTERM, lambda: None)
            except NotImplementedError:  # Windows' event loop has no signal handlers; there SIGTERM ends the drain
                pass
            deadline = loop.time() + DRAIN_SECONDS
            while adapter.waiting() and not owner.done() and loop.time() < deadline:
                await asyncio.sleep(0.05)
            owner.cancel()
            return 0
        # The owner's side ended first, or a send to it failed: either way the connection is gone.
        for task in (owner, client):
            if not task.done():
                task.cancel()
        error = next((task.exception() for task in done if task.exception() is not None), None)
        _say(f"the connection to Hermes' gateway ended ({error or f'close code {socket.close_code}'})")
        # A gateway going down closes with going-away: the TUI may wait for it to come back. Any other end stays 1.
        return NOT_READY_EXIT if error is None and socket.close_code == GOING_AWAY else 1


def _say(text: str) -> None:
    sys.stderr.write(f"omh-attach: {text}\n")
    sys.stderr.flush()


def run_stdio_entry() -> int:
    """A Hermes without the attach API: its stdio entry, in this process, as `python -m tui_gateway.entry` ran it."""
    from tui_gateway.entry import main as stdio_main

    code = stdio_main()
    return code if isinstance(code, int) else 0


def main() -> int:
    try:
        # First, as in every Hermes entry point: importing it selects Hermes' dependency environment. Hermes from
        # 2026-05-08 to 2026-06-23 has no `harden_import_path` (the import still ran the module); later ones also
        # run it on import.
        from hermes_bootstrap import harden_import_path
    except ImportError:
        pass
    else:
        harden_import_path()
    api = attach_api()
    if api is None:
        return run_stdio_entry()
    try:
        launch = dict(os.environ)  # a copy: what reads it cannot change this process's environment
        options, tool_progress = launch_options(launch), launch_tool_progress(launch)
    except ValueError as error:
        _say(str(error))
        return 1
    cwd = next((os.environ[name] for name in ("HERMES_TUI_CWD", "HERMES_CWD", "TERMINAL_CWD") if os.environ.get(name)),
               os.getcwd())
    for name in LAUNCH_POLICY_ENV:
        os.environ.pop(name, None)
    try:
        url, protocols = api.grant()
    except (GatewayNotReady, *NOT_READY_OS_ERRORS) as error:  # a restart's verdict; a socket missing, refused, silent
        _say(str(error))
        return NOT_READY_EXIT
    except (OSError, RuntimeError, ValueError, LookupError, AttributeError, TypeError) as error:
        # The failures Hermes' own bootstrap reports: discovery, socket I/O, bad JSON, a refused grant.
        _say(str(error))
        return 1
    try:
        return asyncio.run(relay(api, url, protocols, Adapter(options, tool_progress, cwd=cwd)))
    except NOT_READY_OS_ERRORS as error:  # refused, reset or silent: a gateway that is not answering yet
        _say(f"could not reach Hermes' gateway: {error}")
        return NOT_READY_EXIT
    except (OSError, *api.errors) as error:  # a refused upgrade or ticket is the client's own error
        _say(f"could not reach Hermes' gateway: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
