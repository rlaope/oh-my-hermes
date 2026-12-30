"""Foreground, user-authorized goal continuation shared by the OMH terminal and desktop.

The front end owns admission, user input and the clock that wakes its own event loop. This module
only evaluates a turn and returns bounded text to that same conversation. No launch, timer or API.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
import hashlib
import json
import math
from pathlib import Path
import re
import time
from typing import Any

from . import dag_define_gate, delegation_ledger, persistent_evidence, persistent_progress, runtime_paths
from .awareness_delivery import LOCK_MECHANISM_NONE, _awareness_delivery_lock, _write_delivery_record
from .consistency_trigger import is_readonly_shell_command
from .persistent_input import DISABLED, HELP as HELP, parse as parse, policy, state_path
from .text_fold import normalized_phrase
from .workflow_commands import expand_workflow_command

_SCHEMA = "omh_persistent/v1"
_LIMITS = {
    "rounds": (50, 500), "minutes": (120, 1440), "errors": (3, 10), "stalls": (3, 10),
}
_SIGNALS = re.compile(r"Persistent: (complete|blocked|continue|wait ([1-9][0-9]{0,4}))", re.IGNORECASE)
_LIVE = {"active", "waiting", "armed"}
_STATES = _LIVE | {"idle", "paused", "stopped", "done"}
# Keep the v1 checkpoint values so existing sessions can be reopened and the
# no-unverified-DAG rule uses the same key across an upgrade.
_STRATEGY_NAMES = {"Auto": "Auto", "ULW": "Agents", "DAG-ULW": "DAG"}
CYCLE_GUIDANCE = (
    "Use the Persistent planning cycle (ulw-loop): identify the next unmet outcome, plan the smallest "
    "safe step, research only what is missing, implement, review and check the result. "
    "Use the evidence to choose the next step within this same objective and budget. "
)
_RULES = (
    "Persistent mode is active for this objective only. Work within the user's original scope and approvals. "
    "Confirm the user actually requests sustained execution. If unclear or quoted, use the blocked signal. "
    "Continue safe work without asking for a routine go-ahead. Use the requested workflow. "
    + CYCLE_GUIDANCE
    + "For code changes use DAG (omh_dag) with distinct implementation, independent read-only review "
    "(role review, category review-deep or review-wide) and verify nodes. Run real checks after changes. "
    "Do not start another goal or persistent loop. Stop for a decision, an unsafe step or exhausted repairs "
    "with no independent work. Finish each answer with one exact line: "
    "'Persistent: continue' for more work, 'Persistent: wait 60' for a pending external check (seconds), "
    "'Persistent: blocked' if a person is needed, or 'Persistent: complete' after reporting verification evidence."
)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()


def _limits(home: Path) -> dict[str, Any]:
    try:
        text = (home / "config.yaml").read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    result: dict[str, Any] = {}
    for name, (default, maximum) in _LIMITS.items():
        raw = runtime_paths.plugin_setting_text(text, "persistent_max_" + name)
        value = default if raw is None else int(raw)
        if not 1 <= value <= maximum:
            raise ValueError(name)
        result[name] = value
    raw = runtime_paths.plugin_setting_text(text, "persistent_max_spend_usd")
    cap = None if raw is None else float(raw)
    if cap is not None and (not math.isfinite(cap) or cap < 0):
        raise ValueError("spend")
    return {**result, "spend": cap}


def _payload(result: object) -> Mapping[str, Any]:
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (ValueError, RecursionError):
            return {}
    return result if isinstance(result, Mapping) else {}


def may_write(name: str, args: object, runs: list[str]) -> bool:
    """Only children of a tracked DAG already have independent review coverage."""
    if name == "delegate_task":
        goals = dag_define_gate._spawned_goals(args)
        return not goals or any(delegation_ledger.dag_binding(goal).get("run") not in runs for goal in goals)
    return name in ("execute_code", "write_file", "patch") or (
        name == "terminal" and not is_readonly_shell_command(name, args))


class Persistent:
    """One foreground owner. The file holds budgets and evidence identifiers, never message text."""

    def __init__(self, omh_home: str | Path, hermes_home: str | Path, session_id: str, *,
                 clock: Callable[[], float] = time.time):
        self._clock = clock
        self._session = session_id
        self._home, self._hermes = Path(omh_home), Path(hermes_home)
        self._path = state_path(self._home, self._hermes, session_id)
        self._title = ""
        self._first_prompt = ""
        self._reason = ""
        self._deadline = 0.0
        self._due = 0.0
        self._seen: list[str] = []
        self._turn_admitted = False
        self._turn_progress = False
        self._turn_error = False
        self._record: dict[str, Any] = {}
        self._state = "idle"
        self._revision = 0
        self._valid = bool(omh_home and hermes_home and session_id.strip())
        if not self._valid:
            self._reason = "No durable session"
            return
        try:
            data = self._read()
            if data:
                self._restore(data)
        except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
            self._unavailable()

    @property
    def state(self) -> str:
        return self._state

    def _unavailable(self) -> None:
        self._valid = False
        self._state = "paused"
        self._reason = "Persistent state changed or unavailable. Reopen this session."

    def _read(self) -> dict[str, Any]:
        directory = self._path.parent
        if directory.is_symlink() or directory.parent.is_symlink() or self._path.is_symlink():
            raise ValueError("unsafe state path")
        try:
            with self._path.open("rb") as stream:
                raw = stream.read(32769)
        except FileNotFoundError:
            return {}
        if len(raw) > 32768:
            raise ValueError("oversized state")
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("schema_version") != _SCHEMA:
            raise ValueError("bad schema")
        return data

    def _restore(self, data: dict[str, Any]) -> None:
        for field in ("rounds", "errors", "stalls", "revision", "steps"):
            if type(data[field]) is not int or data[field] < 0:
                raise ValueError(field)
        for name, (_, maximum) in _LIMITS.items():
            value = data["limits"][name]
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError(name)
        cap = data["limits"]["spend"]
        if cap is not None and (type(cap) not in (int, float) or not math.isfinite(cap) or cap < 0):
            raise ValueError("spend")
        if (type(data["code"]) is not bool or type(data["verified"]) is not bool
                or type(data.get("first_admitted", False)) is not bool
                or (data.get("first_admitted") and (not data["objective"] or not data["rounds"]))
                or data["review"] not in ("pending", "passed", "unverified")
                or not isinstance(data["objective"], str) or (data["objective"] and not re.fullmatch(
                    "[a-f0-9]{64}", data["objective"]))
                or type(data["started"]) not in (int, float)
                or ("last_write" in data and (not math.isfinite(data["last_write"])
                                               or data["last_write"] < data["started"]))
                or data["state"] not in _STATES or data["strategy"] not in _STRATEGY_NAMES
                or not math.isfinite(data["started"]) or data["started"] > self._clock()
                or not isinstance(data["seen"], list) or len(data["seen"]) > 64
                or not all(isinstance(item, str) and re.fullmatch("[a-f0-9]{64}", item) for item in data["seen"])
                or not isinstance(data["runs"], list) or len(data["runs"]) > 48
                or not all(isinstance(item, str) and re.fullmatch("[a-z0-9][a-z0-9-]{0,31}", item)
                           for item in data["runs"])):
            raise ValueError("invalid state")
        history = data.get("history", [])
        segments = {self._session}
        if history:
            segments.update(persistent_evidence._segments(self._hermes, self._session))
        if (not isinstance(history, list) or len(history) > 48
                or any(not isinstance(ref, dict) or ref.get("run") not in data["runs"]
                       or ref.get("session") not in segments for ref in history)
                or any(ref.get("successor") and not any(
                    item.get("run") == ref["successor"] and item.get("strategy") in ("isolate-regression", "change-design")
                    for item in history) for ref in history)):
            raise ValueError("Invalid persistent history")
        self._revision = data["revision"]
        self._record = data
        self._seen = data["seen"]
        self._deadline = data["started"] + data["limits"]["minutes"] * 60
        self._state = data["state"]
        if self._state in _LIVE:
            self._state = "paused"
            self._reason = "Session reopened. Check the goal before resuming."
        elif self._state == "paused":
            self._reason = "Paused"

    def _save(self) -> bool:
        if not self._valid or not self._record:
            return False
        try:
            self._read()  # reject unsafe directories before creating a lock file
            with _awareness_delivery_lock(self._path, timeout_seconds=0.3) as mechanism:
                if mechanism == LOCK_MECHANISM_NONE or self._read().get("revision", 0) != self._revision:
                    self._unavailable()
                    return False
                self._revision += 1
                self._record.update(schema_version=_SCHEMA, state=self.state, revision=self._revision,
                                    seen=self._seen[-64:])
                _write_delivery_record(self._path, self._record)
            return True
        except (OSError, ValueError, RecursionError):
            self._unavailable()
            return False

    def recorded_goal(self) -> tuple[str, float] | None:
        """Last recorded state of an explicitly bound objective, without admitting a turn.

        Reopening a controller holds live work locally. Discovery must still
        describe the saved state, since the original controller may be running.
        """
        if not self._valid or not self._record.get("objective"):
            return None
        return self._record["state"], self._record["started"]

    def status(self) -> dict[str, Any]:
        data = self._record
        limits = data.get("limits", {})
        wait = self.due_in()
        return {"state": self.state, "title": self._title, "strategy": _STRATEGY_NAMES[data.get("strategy", "Auto")],
                "rounds": data.get("rounds", 0), "max_rounds": limits.get("rounds", 50),
                "elapsed_seconds": max(0, int(self._clock() - data["started"])) if data else 0,
                "max_seconds": limits.get("minutes", 120) * 60, "reason": self._reason,
                "progress": "1 step" if data.get("steps") == 1 else f"{data.get('steps', 0)} steps", "wait_seconds": math.ceil(wait),
                "review": data.get("review", "pending")}

    def line(self) -> str:
        s = self.status()
        if self.state == "idle":
            return self._reason or "Persistent mode is off."
        if self.state == "armed":
            return "Persistent mode armed for your next message. /persistent stop cancels."
        parts = [f"Persistent {self.state}", s["strategy"], f"{s['rounds']}/{s['max_rounds']} rounds",
                 f"{s['elapsed_seconds'] // 60}/{s['max_seconds'] // 60} min",
                 s["progress"], f"review {s['review']}"]
        if self._record.get("approach"):
            parts.append("strategy " + self._record["approach"])
        if self.state == "waiting":
            parts.append(f"next in {s['wait_seconds']}s")
        if self._reason:
            parts.append(self._reason)
        return " · ".join(parts)

    def command(self, action: str, objective: str = "") -> str:
        """A human action. Only a successful start or resume can produce a prompt."""
        if action == "status" or not self._valid:
            return ""
        if action == "stop":
            if self.state in _LIVE or self.state == "paused":
                self._first_prompt = ""
                self._state, self._reason = "stopped", "Stopped by user"
                self._save()
            return ""
        if action == "pause":
            self.hold("Paused by user")
            return ""
        if action == "disabled" or (action in ("start", "resume") and policy(self._hermes) == "off"):
            self._reason = DISABLED
            self.hold(DISABLED)
            return ""
        if action == "resume":
            if self.state != "paused":
                return ""
            if not self._record.get("objective"):
                self._state, self._reason = "armed", ""
                self._save()
                return ""
            if self._record["rounds"] == 0:
                # No objective ever reached the conversation (e.g. missing usage at the first check).
                if not self._first_prompt:
                    return self._pause("The first prompt was never sent. Stop and enter the objective again.")
                return self._admit(self._first_prompt)
            if not self._record.get("first_admitted"):
                # A previous client may have reserved a round without ever handing the objective to Hermes.
                return self._pause("First turn unconfirmed. Stop and enter the objective again.")
            decision, message = self._assessment()
            if decision in ("hold", "wait"):
                return self._pause(message)
            self._record.update(stalls=0, errors=0)
            return self._admit("Resume the user's persistent objective from this session. "
                               "Check the last checkpoint and current state first. If context is missing, stop. " + message)
        if action != "start":
            return ""
        if self.state in ("active", "waiting", "paused"):
            self._reason = "An objective already exists. Resume it or stop it before starting another."
            return ""
        try:
            limits = _limits(self._hermes)
        except (ValueError, OSError, OverflowError):
            self._reason = "Check the persistent limits in the Hermes profile."
            return ""
        objective = objective.strip()
        self._title = " ".join(objective.split())[:100]
        words = normalized_phrase(expand_workflow_command(objective)).split()
        first = words[0].lstrip("/").rstrip(":") if words else ""
        if "dag-ulw" in words or first == "dag-ulw" or words[:2] in (["dag", "ulw"], ["ulw", "dag"]):
            strategy = "DAG-ULW"
        elif first in ("ulw-work", "ultrawork") or "ulw" in words:
            strategy = "ULW"
        else:
            strategy = "Auto"
        self._seen = []
        self._reason = ""
        self._record = {"objective": _hash(objective) if objective else "", "strategy": strategy,
                        "first_admitted": False,
                        "limits": limits, "started": self._clock(), "rounds": 0, "errors": 0, "stalls": 0,
                        "runs": [], "steps": 0, "review": "pending", "code": False, "verified": False}
        self._deadline = self._record["started"] + limits["minutes"] * 60
        if not objective:
            self._state = "armed"
            self._save()
            return ""
        self._first_prompt = "User objective:\n" + objective
        return self._admit(self._first_prompt)

    def hold(self, reason: str) -> None:
        if self.state in _LIVE:
            self._pause(reason)

    def _pause(self, reason: str) -> str:
        self._state, self._reason = "paused", reason
        self._save()
        return ""

    def _limit(self) -> str:
        if policy(self._hermes) == "off":
            return DISABLED
        data = self._record
        if self._clock() < data["started"] or self._clock() >= self._deadline:
            return "Time limit reached"
        limits = data["limits"]
        for name in ("rounds", "errors", "stalls"):
            if data[name] >= limits[name]:
                return {"rounds": "Round limit reached", "errors": "Consecutive error limit reached",
                        "stalls": "No new evidence. Change the approach before resuming."}[name]
        if limits["spend"] is not None:
            return persistent_evidence.spend_hold(self._hermes, self._home, self._session, limits["spend"])
        return ""

    def _admit(self, prompt: str) -> str:
        if reason := self._limit():
            return self._pause(reason)
        self._first_prompt = ""
        self._turn_admitted = self._turn_progress = self._turn_error = False
        self._state, self._reason = "active", ""
        self._record["rounds"] += 1
        if not self._save():
            return ""
        return f"{prompt}\n\n{_RULES}"

    def admitted(self) -> bool:
        """The owner matched this prompt's receipt to its actual turn start, in either order."""
        if self.state != "active":
            return False
        if not self._record["first_admitted"]:
            self._record["first_admitted"] = True
            if not self._save():
                return False
        self._turn_admitted = True
        return True

    def observe(self, name: str, result: object, args: object = None) -> None:
        """Record distinct work, never a chat message, status poll, or asserted completion."""
        if self.state != "active" or not self._turn_admitted:
            return
        row = _payload(result)
        data = self._record
        # A shell command may write files even before exiting nonzero. Missing results
        # also cannot establish a clean tree. Invalidate earlier review immediately.
        # Only children bound to a tracked graph are already covered by its producer/reviewer checks.
        # A free-standing delegation (including a missing or truncated goal) may itself change files.
        if may_write(name, args, data["runs"]) and not (name in ("write_file", "patch") and row.get("no_change")):
            data.update(code=True, verified=False, review="pending", last_write=self._clock())
        if (row.get("status") in ("denied", "cancelled", "interrupted", "approval_required")
                or row.get("approval_required") or name in ("clarify", "request_user_input")):
            self._pause("Waiting for a decision")
            return
        if name == "omh_dag" and (row.get("truncated") or row.get("partial") or not row):
            # Large replies can be shortened by Hermes. A request id alone cannot prove what was accepted.
            self._pause("DAG result incomplete. Check the run before resuming.")
            return
        if not row:
            return
        if row.get("error") or row.get("success") is False or row.get("exit_code") not in (None, 0):
            self._turn_error = True
            return
        if name == "omh_dag":
            if row.get("schema_version") != "omh_dag_result/v1":
                return
            if row.get("next_refused") or row.get("state") in ("paused", "cancelled"):
                self._pause("DAG paused or next step refused")
                return
            if row.get("status") != "ok":
                self._turn_error = True
                return
            run = row.get("run")
            if not isinstance(run, str) or not re.fullmatch("[a-z0-9][a-z0-9-]{0,31}", run):
                return
            if row.get("action") == "status":
                return
            if run not in data["runs"]:
                if len(data["runs"]) >= 48:
                    self._pause("Run limit reached")
                    return
                data["runs"].append(run)
            data["strategy"] = "DAG-ULW"
            nodes = row.get("nodes")
            if not isinstance(nodes, list):
                return
            key = [run, [(n.get("id"), n.get("attempts"), n.get("state"))
                         for n in nodes if isinstance(n, Mapping)]]
        elif (name == "write_file" and type(row.get("bytes_written")) is int and row["bytes_written"] >= 0
              or name == "patch" and row.get("success") is True and not row.get("no_change")):
            key = args
        elif name in ("terminal", "execute_code"):
            if name == "terminal" and row.get("exit_code") != 0:
                return
            key = args
        elif name in ("todo", "todo_write") and row.get("todos"):
            key = row["todos"]
        else:
            return
        try:
            fingerprint = _hash(name + json.dumps(key, sort_keys=True))
        except (ValueError, TypeError, RecursionError):
            return
        if fingerprint not in self._seen:
            self._seen = [*self._seen[-63:], fingerprint]
            self._turn_progress = True
            data["steps"] += 1

    def _assessment(self) -> tuple[str, str]:
        data = self._record
        if not data["runs"]:
            return "continue", ""
        links = data.setdefault("history", [])
        for run in data["runs"]:
            if not any(item["run"] == run for item in links):
                links.append({"session": self._session, "run": run})
        # A stale client must not create a successor after another window pressed Stop.
        try:
            with _awareness_delivery_lock(self._path, timeout_seconds=0.3) as mechanism:
                if mechanism == LOCK_MECHANISM_NONE or self._read().get("revision") != self._revision:
                    return "hold", "Session changed. Check the current objective."
                action, message, review = persistent_progress.advance(
                    self._hermes, self._home, self._session, links, self._clock(),
                    data.get("last_write", data["started"]), objective=data["objective"],
                    may_replan=not self._limit())
        except (OSError, ValueError, RecursionError):
            return "hold", "Could not confirm the persistent checkpoint."
        data["runs"] = [item["run"] for item in links]
        if len(links) > 1 and any("successor" in item for item in links):
            data["approach"] = next((item["strategy"] for item in reversed(links) if "strategy" in item), "initial")
        data["review"] = review
        return action, message

    def finish(self, text: str, *, error: bool = False) -> None:
        """One observed end per admitted turn. A marker cannot grant authority or verify its own work."""
        if self.state != "active":
            return
        if not self._turn_admitted:
            self._pause("Turn start unconfirmed. Check the chat before resuming.")
            return
        data = self._record
        lines = text.strip().splitlines() if isinstance(text, str) else []
        marker = _SIGNALS.fullmatch(lines[-1].strip()) if lines and not error else None
        signal = marker[1].lower() if marker else ""
        body = lines[:-1] if marker else lines
        last = next((line.strip() for line in reversed(body) if line.strip()), "")
        if signal == "blocked" or last.endswith(("?", "？")):
            self._pause("Waiting for a decision")
            return
        if error and not re.search(r"(?i)\b(?:429|50[234]|timeout|timed out|temporarily unavailable|rate limit)\b", text):
            self._pause("Turn failed. Check the error before resuming.")
            return
        if error and self._turn_progress:
            self._pause("Partial work recorded. Check it before resuming.")
            return
        action, message = self._assessment()
        if action == "hold":
            self._pause(message)
            return
        failed = error or self._turn_error
        if signal == "complete" and not failed:
            if action == "verified":
                self._state, self._reason = "done", message
                data["verified"] = True
                self._save()
                return
            if not data["runs"] and not data["code"] and data["strategy"] != "DAG-ULW":
                self._state, self._reason = "done", "Reported complete · no independent verification"
                data["review"] = "unverified"
                self._save()
                return
            if not message:
                message = "Use a separate read-only review and a verification node to check the changes before closing."
        external = bool(marker and marker[2])
        data["errors"] = data["errors"] + 1 if failed else 0
        if self._turn_progress:
            data["stalls"] = 0
        elif action != "wait":
            data["stalls"] += 1
        if reason := self._limit():
            self._pause(reason)
            return
        delay = max(3, min(3600, int(marker[2]))) if external and marker else 3
        if action == "wait" or error:
            delay = max(delay, 15)
        self._state = "waiting"
        self._due = min(self._clock() + delay, self._deadline)
        self._reason = ("Waiting for an external check" if external else message if action == "wait"
                        else "Retry after a temporary error" if error else "Next authorized step")
        self._save()

    def due_in(self) -> float:
        return max(0.0, self._due - self._clock()) if self.state == "waiting" else 0.0

    def take(self, *, live_child: bool = False) -> str:
        """The owner calls this only after rechecking the user's input and the session's eligibility."""
        if self.state != "waiting" or self.due_in() > 0:
            return ""
        if reason := self._limit():
            return self._pause(reason)
        action, message = self._assessment()
        if action == "hold":
            return self._pause(message)
        if action == "wait" or live_child:
            self._due = min(self._clock() + 15, self._deadline)
            self._reason = "Waiting for delegated work" if live_child else message
            return ""
        next_step = message if action == "continue" and message else (
            "Assess the original objective against the evidence. Report the verified result if complete."
            if action == "verified" else "Check the last result and continue the next authorized step.")
        return self._admit("Continue the original persistent objective in this conversation. "
                           "Keep all previous constraints. " + next_step)
