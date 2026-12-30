"""Direct controls for OMH's existing checkpoint and Hermes Kanban clients."""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import TYPE_CHECKING

from omh.plugin_bundle.omh import persistent_input
from omh.tui.kanban_actions import KanbanClient, KanbanError

from task_views import payload, text

if TYPE_CHECKING:
    from omh.plugin_bundle.omh.persistent import Persistent

_LIVE = ("active", "armed", "waiting")
_RECEIPT = re.compile(r"Hermes Kanban task (t_[0-9a-f]{4,64}) · ([a-z]+)\. ")
_CHECK = re.compile(r"Persistent task (t_[0-9a-f]{4,64}) · (.*?) · Kanban ([a-z]+) · ")
_HOLD_EVENTS = {
    "input", "decision", "approval.request", "clarify.request", "secret.request", "sudo.request",
    "error", "session.replay_gap", "session.disconnected", "session.interrupted",
}


def conflict(control: dict) -> bool:
    return any(payload(control.get(key)).get("status") in ("active", "paused")
               for key in ("goal", "loop"))


class Foreground:
    """Bind an automatic step to its own accepted main turn, never to a sibling's events."""

    def __init__(self, call, env: dict, sid: str, stored: str, info: dict):
        self.call, self.env, self.sid, self.stored = call, env, sid, stored
        self.params = {"session_id": sid}
        self.mode: Persistent | None = None
        self.ticket: str | None = None
        self.started = False
        self.start_deadline = 0.0
        self.busy = bool(info.get("running"))
        self.draft = False
        self.plan = bool(info.get("plan_mode"))
        self.occupied = conflict(info)
        self.background: dict[tuple[str, str], dict] = {}
        self.confirmation: tuple[str, str, float] | None = None
        self.home = env.get("HERMES_HOME")
        self.omh = env.get("OMH_HOME")
        if self.omh and self.home and stored and persistent_input.state_path(self.omh, self.home, stored).is_file():
            self.mode = self._checkpoint()

    def _checkpoint(self) -> Persistent:
        # Ordinary chats have no checkpoint and need none of the evidence engine.
        from omh.plugin_bundle.omh.persistent import Persistent

        return Persistent(self.omh, self.home, self.stored)

    def view(self) -> dict | None:
        if not self.mode or self.mode.state == "idle":
            return None
        data = self.mode.status()
        state = {"active": "running", "waiting": "running", "done": "completed"}.get(
            self.mode.state, self.mode.state)
        return {**data, "objective": data["title"], "status": state,
                "turns": data["rounds"], "max_turns": data["max_rounds"]}

    def hold(self, reason: str) -> None:
        if self.mode and self.mode.state in _LIVE:
            self.mode.hold(reason)
        self.confirmation = None

    def ready(self, *, automatic: bool = False) -> bool:
        """Read current gateway authorities just before taking any round."""
        if self.busy or self.plan or self.draft or self.ticket is not None:
            raise ValueError("Persistent requires an idle session with no pending input.")
        if not self.stored or not self.home or not self.omh:
            raise ValueError("Persistent needs a stored session in a local OMH profile.")
        if persistent_input.policy(self.home) == "off":
            raise ValueError(persistent_input.DISABLED)
        return self.verify_idle(automatic=automatic)

    def verify_idle(self, *, automatic: bool = False) -> bool:
        """Recheck the live session binding and independent gateway owners immediately before admission."""
        sessions = self.call("session.active_list", {}).get("sessions", [])
        row = next((r for r in sessions if r.get("id") == self.sid), {})
        if row.get("session_key") != self.stored or row.get("status") != "idle":
            raise ValueError("The session is busy, still starting, or no longer attached.")
        control = self.call("session.control.read", self.params).get("control")
        if not isinstance(control, dict) or "goal" not in control or conflict(control):
            raise ValueError("Check this session's Hermes goal or loop before starting work.")
        self.occupied = False
        if self.call("approval.pending", self.params).get("approvals") != []:
            raise ValueError("A decision is waiting for you.")
        children = self.call("subagent.list", self.params).get("subagents")
        if not isinstance(children, list) or (children and not automatic):
            raise ValueError("Wait for the running subagents to finish.")
        return bool(children)

    def _submit(self, prompt: str) -> dict:
        try:
            receipt = self.call("prompt.submit", {**self.params, "text": prompt})
        except Exception:
            self.hold("Submission unconfirmed. Check Hermes before resuming.")
            raise
        ticket = text(receipt.get("admission_id"))
        status, ref = receipt.get("status"), receipt.get("ref")
        if ((status not in ("started", "streaming") and not (status == "queued" and ticket))
                or (ref is not None and payload(ref).get("session_id") != self.sid)):
            self.hold("Missing or mismatched admission. Check Hermes before resuming.")
            return {"submitted": False}
        # The direct legacy stdio transport omits both IDs. An empty ID can never match a tagged event.
        self.ticket, self.started = ticket, False
        self.start_deadline = time.monotonic() + 60
        return {"submitted": True, "admission_id": ticket}

    def _kanban(self, objective: str, *, lookup: bool, confirmed: bool) -> dict:
        if not self.home or not self.stored:
            raise ValueError("Background work needs a stored local session.")
        home = Path(self.home)
        profile = home.name if home.parent.name == "profiles" else "default"
        client = KanbanClient(self.env)
        try:
            if lookup:
                parts = objective.split()
                board = parts[1] if len(parts) == 2 else client.board(for_create=True)
                result = client.persistent_task_status(profile, parts[0] + " " + board)
                if match := _CHECK.match(result):
                    key, state, native = match.groups()
                    self.background[(board, key)] = {"task_id": key, "status": state, "board": board,
                                                     "kanban_status": native}
                return {"message": result}
            if self.mode and self.mode.state in _LIVE:
                raise ValueError("Pause the foreground objective before starting background work.")
            self.ready()
            board = client.board(for_create=True)
            if not confirmed:
                self.confirmation = objective, board, time.monotonic() + 120
                return {"confirmation": (
                    f"Create a Hermes Kanban goal for {profile} on {board}? It runs separately in a "
                    "temporary workspace. Use full paths for files you want to keep.\n\n" + objective)}
            proof, self.confirmation = self.confirmation, None
            if not proof or proof[:2] != (objective, board) or time.monotonic() > proof[2]:
                raise ValueError("The objective, board or confirmation changed. Review the request again.")
            result = client.create_persistent_task(profile, self.stored, objective)
            match = _RECEIPT.match(result)
            if match and f"/persistent status {match[1]} {board}." in result:
                key, state = match.groups()
                self.background[(board, key)] = {"task_id": key, "status": state, "board": board}
            return {"message": result}
        except KanbanError as error:
            raise ValueError(str(error)) from None

    def command(self, command: str, confirmed: bool) -> dict:
        action, objective = persistent_input.parse(
            command, policy=persistent_input.policy(self.home)) or ("invalid", "")
        if action in ("invalid", "help"):
            return {"message": persistent_input.HELP}
        if action == "disabled":
            self.hold(persistent_input.DISABLED)
            raise ValueError(persistent_input.DISABLED)
        if action in ("background", "task"):
            return self._kanban(objective, lookup=action == "task", confirmed=confirmed)
        if not self.omh or not self.home or not self.stored:
            raise ValueError("Persistent needs a stored local OMH session.")
        if not self.mode:
            self.mode = self._checkpoint()
        if action in ("start", "resume"):
            self.ready()
        prompt = self.mode.command(action, objective)
        response = self._submit(prompt) if prompt else {}
        if action == "stop" and self.started and self.mode.state == "stopped":
            self.call("session.interrupt", self.params)
            self.started = False
            self.ticket = None
        return {**response, "message": self.mode.line()}

    def event(self, kind: str, data: dict) -> None:
        if kind == "session.control.update":
            self.occupied = conflict(payload(data.get("control")))
            if self.occupied:
                self.hold("A Hermes goal or loop owns this session.")
        if kind == "session.info" and "plan_mode" in data:
            self.plan = bool(data["plan_mode"])
            if self.plan:
                self.hold("Plan mode is active.")
        if kind == "session.info" and "running" in data and not data["running"]:
            self.busy = False
            if self.started:
                self.started = False
                self.ticket = None
        if kind in _HOLD_EVENTS:
            self.hold("Another input, a decision or a connection change needs attention.")
            if kind in ("error", "session.interrupted", "session.disconnected", "session.replay_gap"):
                self.busy = False
                self.started = False
                self.ticket = None
        if kind not in ("message.start", "tool.start", "tool.complete", "message.complete"):
            return
        if kind == "message.start":
            self.busy = True
        elif kind == "message.complete":
            self.busy = False
        mode = self.mode
        if not mode:
            return
        if self.ticket is None or self.ticket != text(data.get("admission_id")):
            self.hold("Another or unconfirmed turn took this session.")
            self.started = False
            self.ticket = None
            return
        if kind == "message.start":
            if mode.state == "stopped":
                self.call("session.interrupt", self.params)
            elif self.started or not mode.admitted():
                self.hold("Could not verify this turn's start.")
            else:
                self.started = True
            return
        if not self.started:
            self.hold("Turn start was not observed.")
        if kind == "message.complete":
            self.ticket, self.started = None, False
        if mode.state != "active":
            return
        if kind == "tool.complete":
            result = data.get("result")
            if data.get("is_error"):
                result = {**payload(result), "error": "Tool failed"}
            mode.observe(text(data.get("name")), result, data.get("args"))
        elif kind == "message.complete":
            status = data.get("status")
            if (status not in ("complete", "error") or self.draft or self.occupied or self.plan
                    or any(data.get(key) for key in ("paused", "unsaved", "partial", "queued"))):
                self.hold("Turn interrupted or awaiting input.")
                return
            error = text(data.get("error")) or text(data.get("failure_reason"))
            mode.finish(error or text(data.get("text")), error=bool(error) or status == "error")

    def tick(self) -> None:
        mode = self.mode
        if not mode:
            return
        if self.ticket is not None and not self.started and time.monotonic() > self.start_deadline:
            self.hold("Turn start was not confirmed. Check the conversation before resuming.")
            self.ticket = None
        if mode.state == "waiting" and mode.due_in() <= 0:
            try:
                live = self.ready(automatic=True)
                prompt = mode.take(live_child=live)
                if prompt:
                    self._submit(prompt)
            except Exception:
                # Automatic work fails closed. Never replay a prompt on an ambiguous transport error.
                self.hold("Could not confirm an idle session. Check Hermes before resuming.")
