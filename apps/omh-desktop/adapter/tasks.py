"""Desktop tasks for a single attached Hermes profile. Called on the adapter's serial lane."""

from __future__ import annotations

from pathlib import Path
import threading
import time

from omh.plugin_bundle.omh.workflow_commands import expand_workflow_command

from task_views import Checklist, read_dag, text


class Session:
    def __init__(self, call, env: dict, sid: str, stored: str, info: dict):
        # The task pump starts at connect, before any conversation needs a controller.
        from task_persistent import Foreground
        from timeline import Timeline

        self.sid, self.stored = sid, stored
        self.omh = Path(env["OMH_HOME"]) if env.get("OMH_HOME") else None
        self.home = Path(env["HERMES_HOME"]) if env.get("HERMES_HOME") else None
        self.controller = Foreground(call, env, sid, stored, info)
        self.timeline = Timeline(self.omh, self.home, stored)
        self.timeline.project(self.controller.mode, self.controller.view(), restoring=True)
        self.checklist = Checklist()
        self.dag = None
        self.refresh_at = 0.0
        self.published: dict = {}

    def refresh(self) -> None:
        if not self.omh or not self.home or not self.stored:
            return
        self.checklist.project(self.omh, self.home, self.stored)
        self.dag = read_dag(self.omh, self.home, self.stored)
        self.refresh_at = time.monotonic() + 2

    def snapshot(self) -> dict:
        goal = self.timeline.project(self.controller.mode, self.controller.view())
        return {"todos": self.checklist.rows, "dag": self.dag, "persistent": goal,
                "background": list(self.controller.background.values())}


class Tasks:
    def __init__(self, call, emit, env):
        self.call, self.emit, self.env = call, emit, env
        self._lock = threading.RLock()
        self.sessions: dict[str, Session] = {}
        self.current = ""

    def open(self, session_id, stored_id, history, todo_state=None, info=None) -> dict:
        with self._lock:
            return self._open_locked(session_id, stored_id, history, todo_state=todo_state, info=info)

    def _open_locked(self, session_id, stored_id, history, todo_state=None, info=None) -> dict:
        if self.current and self.current != session_id:
            self._leave(self.sessions[self.current])
        state = self.sessions.get(session_id)
        if not state or state.stored != stored_id:
            if state:
                self._leave(state)
            state = Session(self.call, self.env, session_id, stored_id, info or {})
            self.sessions[session_id] = state
        # Rebinding the same live handle leaves its previous stored session.
        # That clears current, so claim the new controller only after the swap.
        self.current = session_id
        state.info = dict(info or {})
        state.checklist.restore(history or [], todo_state)
        state.refresh()
        state.published = state.snapshot()
        return state.published

    def _publish(self, state: Session) -> None:
        data = state.snapshot()
        if data != state.published:
            self.emit("tasks.updated", {"session_id": state.sid, **data})
            state.published = data

    def _leave(self, state: Session) -> None:
        state.dag_confirmation = None
        state.controller.hold("Conversation left. Resume explicitly to continue.")
        self._publish(state)
        if self.current == state.sid:
            self.current = ""

    def _workflow(self, state: Session, command: str) -> dict:
        expanded = expand_workflow_command(command)
        if expanded == command and command.split(maxsplit=1)[0] not in ("/dag-ulw", "/ulw-work"):
            raise ValueError("Enter /dag or /agents followed by a task.")
        parts = expanded[1:].split(maxsplit=1)
        if len(parts) != 2 or parts[0] not in ("dag-ulw", "ulw-work"):
            raise ValueError("Enter a workflow task on the command line.")
        name, arg = parts
        params = {"session_id": state.sid}
        catalog = self.call("commands.catalog", params)
        for category in catalog.get("categories", []):
            for pair in category.get("pairs", []):
                if pair and text(pair[0]).lstrip("/").casefold() == name:
                    raise ValueError(f"Another Hermes command uses /{name}. Resolve the conflict first.")
        skills = catalog.get("skills")
        if isinstance(skills, dict) and "/" + name not in skills and name not in skills:
            raise ValueError(f"The /{name} skill is unavailable in this profile. Check OMH setup.")
        state.controller.hold("A new workflow was requested.")
        result = self.call("command.dispatch", {**params, "name": name, "arg": arg})
        if result.get("type") != "skill" or not text(result.get("message")):
            raise ValueError(f"Hermes could not load the /{name} skill. Check OMH setup.")
        receipt = self.call("prompt.submit", {**params, "text": result["message"]})
        if receipt.get("status") not in ("started", "streaming", "queued"):
            raise ValueError("Workflow admission was not confirmed. Check the conversation before retrying.")
        return {"submitted": True, "admission_id": text(receipt.get("admission_id")),
                "message": text(result.get("notice"))}

    def handle(self, method, params) -> dict:
        with self._lock:
            return self._handle_locked(method, params)

    def _handle_locked(self, method, params) -> dict:
        state = self.sessions.get(params.get("session_id"))
        if not state:
            raise ValueError("Open a local Hermes session first.")
        response = {}
        controller = state.controller
        try:
            if method == "tasks.leave":
                self._leave(state)
            elif method == "tasks.draft":
                controller.draft = bool(params.get("active"))
            elif method == "tasks.get":
                # Returning to a cached tab after tasks.leave reconnects its read-only projections.
                if not self.current:
                    self.current = state.sid
                state.refresh()
            elif method in ("tasks.dag.options", "tasks.dag.commands", "tasks.dag.retry", "tasks.dag.continue",
                            "tasks.dag.pause", "tasks.dag.resume", "tasks.dag.stop_node"):
                from dag_actions import dag_action

                response = dag_action(state, self.current, method, params, self.env, self._workflow)
            elif method == "tasks.command":
                if self.current and self.current != state.sid:
                    raise ValueError("Switch to that conversation before sending a task command.")
                self.current = state.sid
                command = text(params.get("text"))
                name = command.split(maxsplit=1)[0].lower() if command else ""
                if command.lower() in ("/todos", "/dag", "/dag status", "/agents"):
                    state.refresh()
                elif name in ("/dag", "/agents", "/dag-ulw", "/ulw-work"):
                    response = self._workflow(state, command)
                elif name in ("/persistent", "/ulw-loop"):
                    # A direct composer submission consumes that draft. A toolbar control, an
                    # automatic round and a cancelled background confirmation may not consume it.
                    previous = controller.draft
                    if params.get("from_draft") is True:
                        controller.draft = False
                    try:
                        response = controller.command(command, params.get("confirmed") is True)
                    except Exception:
                        controller.draft = previous
                        raise
                    if "confirmation" in response:
                        controller.draft = previous
                else:
                    raise ValueError("Unknown task command.")
            else:
                raise ValueError("Unknown task operation.")
            return {**state.snapshot(), **response}
        finally:
            self._publish(state)

    def event(self, event, params):
        with self._lock:
            self._event_locked(event, params)

    def _event_locked(self, event, params):
        sid = params.get("session_id")
        state = self.sessions.get(sid)
        if not state and event in ("plugin.omh.dag.changed", "plugin.omh.dag_state"):
            stored_match = next(
                (s for s in self.sessions.values() if sid and s.stored == sid),
                self.sessions.get(self.current),
            )
            if stored_match:
                stored_match.refresh()
                self._publish(stored_match)
            return
        if not state:
            if event in ("error", "session.replay_gap", "session.disconnected") and not sid:
                for session in self.sessions.values():
                    session.controller.event(event, params)
                    self._publish(session)
            return
        state.controller.event(event, params)
        if event == "todo.updated":
            state.checklist.update(params, observed_at=params.get("timestamp", time.time()))
        elif event == "tool.complete" and params.get("name") in ("todo_list", "todo"):
            if not params.get("is_error"):
                state.checklist.tool_result(params, params.get("timestamp", time.time()))
        elif (event in ("message.complete", "plugin.omh.dag.changed", "plugin.omh.dag_state")
              or event == "tool.complete" and params.get("name") in ("omh_dag", "omh_todo", "delegate_task")):
            state.refresh()
        elif event not in ("message.start", "session.control.update", "session.info", "decision",
                           "input", "session.replay_gap", "error", "approval.request", "clarify.request",
                           "sudo.request", "secret.request", "session.interrupted", "session.disconnected"):
            return
        self._publish(state)

    def tick(self):
        with self._lock:
            state = self.sessions.get(self.current)
            if not state:
                return
            state.controller.tick()
            if time.monotonic() >= state.refresh_at and (
                    state.controller.busy or (state.dag and state.dag.get("status") == "running")):
                state.refresh()
            self._publish(state)

    def close(self):
        with self._lock:
            for state in self.sessions.values():
                state.controller.hold("Desktop disconnected. Resume explicitly to continue.")
                state.snapshot()
            self.sessions.clear()
            self.current = ""
