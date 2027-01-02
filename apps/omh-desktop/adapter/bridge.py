"""OMH Desktop local client. JSON lines on the invoking app's private pipes only."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import queue
import re
import secrets
import subprocess
import sys
import threading
import time

from omh.tui import gateway_contract as contract
from omh.tui.gateway import Event, GatewayCallError, GatewayExited, GatewayTimeout, GatewayUnavailable, ServerRequest

# Finder launches this entry with -I. Only add packaged siblings, never the selected project.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from environment import Environment, files, grep, preview, project_directory, project_fields, project_kind, rules, workspace  # noqa: E402
from gateway_machines import MachineMonitor, MONITOR_READS  # noqa: E402
from chat_media import Media  # noqa: E402
import protocol as rpc  # noqa: E402
from tasks import Tasks  # noqa: E402
from prompt_hints import PromptHints  # noqa: E402
from routing import routing  # noqa: E402
from memory import memory_request  # noqa: E402
from context_settings import context_settings  # noqa: E402
from shop import SHOP_READS, SHOP_WRITES, Shop  # noqa: E402
from app_connections import APP_ACTIONS, APP_READS, Apps  # noqa: E402

INFO = ("model provider reasoning_effort reasoning_effort_wire approval_mode yolo title cwd usage running "
        "stored_session_id profile_name goal plan_mode version pending execution_generation revision")
SHOP = SHOP_READS | SHOP_WRITES
APPS = APP_READS | APP_ACTIONS
WORKSPACE_SCANS = frozenset({"workspace.files", "workspace.grep"})
READS = rpc.SESSION_READS | {
    "session.list", "session.search", "model.options", "session.defaults", "commands.catalog", "cron.list", "plugins.list",
    "session.history", "session.transcript", "workspace.files", "workspace.preview", "workspace.grep", "workspace.rules", "subagent.tail", "media.read", "media.video",
    "model.context", "session.window", "providers.usage", "providers.spend",
    "omh.doctor", "omh.local_models", "omh.skill_eval", "places.snapshot",
}
WORKFLOWS = {"/dag", "/dag-ulw", "/agents", "/ulw-work", "/persistent", "/ulw-loop", "/todos"}
# Latency-critical interrupts and approvals bypass slow serial mutations.
URGENT = {"session.interrupt", "subagent.interrupt", "subagent.steer", "session.steer", "decision"}
# Do not pass through unrelated launcher, approval, config or shell actions.
SLASH = {"status", "usage", "context", "goal", "compress", "branch", "tools", "skills", "btw", "help", "memory"}


class Connection:
    """One authenticated profile. Every session handle belongs to this connection."""

    def __init__(self, client, env, details, emit):
        self.client, self.env, self.details, self.emit = client, env, details, emit
        self._usage_key = secrets.token_bytes(32)
        self.media = Media(env["HERMES_HOME"])
        self.hints = PromptHints(env.get("OMH_HOME"), emit)
        self._lock = threading.RLock()
        self.sessions = {}
        self.listed = {}
        self.pending = {}
        self.confirm = {}
        self.routes = {}
        self.jobs = set()
        self.tasks = Tasks(self.call, emit, env)
        self.shop = Shop(self.call, env)
        self.apps = Apps(self.call, env)

    def call(self, method, params, timeout=None):
        # On large profiles the first history query can take as long as a cold resume.
        cold = method in ("session.create", "session.resume", "session.list")
        return self.client.call(method, params, timeout=timeout or (120 if cold else 65))

    def close(self):
        try:
            self.apps.close()
            self.tasks.close()
        finally:
            self.client.close()

    def _live(self, params):
        sid = rpc.text(params.get("session_id"), 512)
        with self._lock:
            if sid not in self.sessions:
                raise ValueError("Open this conversation in the connected profile first.")
        return sid

    def _info(self, sid, data):
        stored_changed = None
        with self._lock:
            info = self.sessions[sid]["info"]
            info.update(rpc.pick(rpc.with_compressions(data), INFO))
            info["project"] = project_kind(self.env, info.get("cwd"))
            if data.get("stored_session_id") and data["stored_session_id"] != self.sessions[sid]["stored_id"]:
                self.sessions[sid]["stored_id"] = data["stored_session_id"]
                stored_changed = data["stored_session_id"]
            snapshot = dict(info)
        if stored_changed is not None:
            if self.tasks.current == sid:
                self.tasks.open(sid, stored_changed, [], info=snapshot)
            else:
                self.tasks.handle("tasks.leave", {"session_id": sid})
        return snapshot

    def _open(self, method, params):
        if method == "session.create":
            cwd = str(project_directory(self.env, params, create=True))
            result = self.call(method, {"cwd": cwd, "cols": 140})
            requested = ""
        else:
            requested = rpc.text(params.get("session_id"), 512)
            with self._lock:
                live = next((sid for sid, s in self.sessions.items() if requested in (sid, s["stored_id"])), None)
                cached = dict(self.sessions[live], info=dict(self.sessions[live]["info"])) if live else None
                listed_row = dict(self.listed.get(requested) or {})
            if live and cached is not None:
                snapshot = self.call("session.history", {"session_id": live})
                tasks = self.tasks.open(live, cached["stored_id"], snapshot.get("messages"), info=cached["info"])
                return {**cached, "history": rpc.history(snapshot, self.media, live), "tasks": tasks}
            if not listed_row.get("resumable"):
                raise ValueError("Select a resumable conversation from the current profile.")
            result = self.call(method, {"session_id": requested, "cols": 140})
            cwd = listed_row.get("cwd") or ""
        sid = rpc.text(result.get("session_id"), 512)
        info = rpc.pick(rpc.with_compressions(result.get("info") or {}), INFO)
        info.update(rpc.pick(result, "running execution_generation revision pending goal plan_mode"))
        if cwd and not info.get("cwd"):
            info["cwd"] = cwd
        if method == "session.create" and info["cwd"] != cwd:
            raise ValueError("Hermes opened a different working directory. Choose the project again.")
        info["project"] = project_kind(self.env, info.get("cwd"))
        stored = (result.get("stored_session_id") or info.get("stored_session_id")
                  or result.get("resumed") or result.get("session_key") or requested or sid)
        cached = {"session_id": sid, "stored_id": stored, "info": info}
        with self._lock:
            self.sessions[sid] = cached
        tasks = self.tasks.open(sid, stored, result.get("stored_messages") or result.get("messages") or [],
                                todo_state=result.get("todo_state"), info=info)
        return {**cached, **rpc.failed_inflight(result), "history": rpc.history(result, self.media, sid), "tasks": tasks}

    def read(self, method, p):
        if method == "omh.doctor":
            from omh_tools import doctor_report

            if p:
                raise ValueError("Doctor is scoped to the connected profile.")
            return doctor_report(self.env)
        if method == "omh.local_models":
            from omh_tools import local_models_report

            if set(p) - {"timeout_s"}:
                raise ValueError("Unexpected local model probe parameters.")
            return local_models_report(self.env, timeout_s=p.get("timeout_s", 0.6))
        if method == "omh.skill_eval":
            from omh_tools import skill_eval_summary

            root = None
            if p.get("session_id"):
                sid = self._live(p)
                with self._lock:
                    cwd = self.sessions[sid]["info"].get("cwd")
                if cwd and project_kind(self.env, cwd) == "folder":
                    root = workspace(cwd)
            return skill_eval_summary(self.env, root)
        if method == "places.snapshot":
            from places import places_snapshot

            if set(p) - {"limit"}:
                raise ValueError("Unexpected Places query parameters.")
            return places_snapshot(self.call, self.env, self.details["profile"], limit=p.get("limit", 40))
        if method == "providers.spend":
            from provider_spend import provider_spend

            if p:
                raise ValueError("Spend is scoped to the connected profile.")
            return provider_spend(Path(self.env["HERMES_HOME"]))
        if method == "providers.usage":
            from provider_usage import provider_usage

            if set(p) - {"session_id", "refresh"}:
                raise ValueError("Usage is scoped to the connected profile.")
            sid = self._live(p) if "session_id" in p else ""

            def usage_call(name, params):
                return self.client.call(name, params, timeout=10)

            return provider_usage(usage_call, sid, refresh=p.get("refresh") is True, slot_key=self._usage_key)
        if method == "session.defaults":
            # Expose only the two control values, never a whole provider config.
            defaults = {}
            for key, field, allowed in (
                ("reasoning", "reasoning_effort", contract.REASONING_LEVELS),
                ("approval_mode", "approval_mode", ("manual", "smart", "off")),
            ):
                try:
                    value = self.call("config.get", {"key": key}).get("value")
                except (GatewayCallError, GatewayTimeout, ValueError):
                    continue
                if value in allowed:
                    defaults[field] = value
            return defaults
        if method == "session.search":
            from search import search_sessions

            return search_sessions(
                Path(self.env["HERMES_HOME"]),
                self.env,
                p.get("query"),
                limit=p.get("limit", 30),
            )
        if method == "session.list":
            result = rpc.session_list(self.call, self.details["profile"], p.get("page"))
            missing = [row["id"] for row in result["sessions"] if not row.get("cwd")
                       and row["source"].lower() in ("cli", "tui", "desktop", "local")]
            folders = {}
            if missing:
                from offline import stored_folders

                folders = stored_folders(Path(self.env["HERMES_HOME"]), missing)
            with self._lock:
                active = {s["stored_id"]: s["info"].get("cwd") for s in self.sessions.values()}
                for row in result["sessions"]:
                    sid = row["id"]
                    # Enrich the sidebar only. A local read must never grant resume
                    # authority or supply a working directory for a gateway request.
                    self.listed.pop(sid, None)
                    self.listed[sid] = dict(row)
                    row.update(project_fields(self.env, row.get("cwd") or folders.get(sid) or active.get(sid)))
                if len(self.listed) > 2000:
                    keep = set(active) | set(self.sessions)
                    for old in list(self.listed):
                        if len(self.listed) <= 2000:
                            break
                        if old not in keep:
                            self.listed.pop(old, None)
            return result
        if method == "plugins.list":
            return self.shop.installed()
        if method in SHOP:
            return self.shop.handle(method, p)
        if method in APPS:
            return self.apps.handle(method, p)
        if method == "cron.list":
            result = rpc.automations(self.call)
            with self._lock:
                self.jobs = {row["job_id"] for row in result["jobs"] if row.get("job_id")}
            return result
        if method == "session.transcript":
            sid = rpc.text(p.get("session_id"), 512)
            with self._lock:
                known = sid in self.listed
            if not known:
                raise ValueError("Select a conversation from this profile.")
            answer = self.call(method, {"session_id": sid, "order": "latest", "limit": 200})
            return {"history": rpc.history(answer, self.media, sid), "read_only": True}
        if method in ("media.read", "media.video"):
            sid = rpc.text(p.get("session_id"), 512)
            with self._lock:
                in_sessions = sid in self.sessions
                in_listed = sid in self.listed
                cwd = self.sessions[sid]["info"].get("cwd") if in_sessions else None
            if not in_sessions and not in_listed:
                raise ValueError("Open this conversation in the connected profile first.")
            ref = rpc.text(p.get("ref"), 4096)
            if method == "media.video":
                return self.media.read_video(sid, ref, cwd, cache=in_sessions)
            return self.media.read(sid, ref, cwd, cache=in_sessions)
        if method in ("workspace.files", "workspace.preview", "workspace.grep", "workspace.rules"):
            root = None
            if p.get("session_id"):
                sid = self._live(p)
                with self._lock:
                    cwd = self.sessions[sid]["info"].get("cwd")
                if method == "workspace.rules" and (not cwd or project_kind(self.env, cwd) != "folder"):
                    root = None
                else:
                    root = workspace(cwd)
            elif method != "workspace.rules" or p.get("project") == "folder":
                root = project_directory(self.env, p)
            if method == "workspace.files":
                return files(root, str(p.get("query") or "")[:100])
            if method == "workspace.grep":
                return grep(root, str(p.get("query") or "")[:200])
            if method == "workspace.rules":
                return rules(root, Path(self.env["HERMES_HOME"]))
            return preview(root, rpc.text(p.get("path"), 4096))
        if method == "model.context":
            return self._context(p, write=False)
        if method == "model.options":
            sid = self._live(p) if p.get("session_id") else ""
            from omh.coding.model_contracts import contract_effort_option

            result = rpc.models(self.call, sid, p.get("refresh") is True)
            # A model-specific ladder is narrower than the gateway vocabulary.
            # Leave unknown, local and newly advertised names to Hermes.
            for row in result["models"]:
                # Window variants keep the base reasoning ladder unless the
                # provider explicitly advertises different levels for this ID.
                base = re.sub(r"\[\d+[km]\]$", "", row["model"], flags=re.I)
                if row["provider"] == "openai-codex":
                    base = base.removesuffix("-900k")
                ladder = contract_effort_option(row["model"]) or contract_effort_option(base)
                if ladder and "efforts" not in row:
                    row["efforts"] = [v for v in ladder["efforts"] if v in contract.REASONING_LEVELS]
            with self._lock:
                self.routes[sid] = {(r["model"], r["provider"]): r["context"] for r in result["models"]
                                    if not r.get("unavailable") and r.get("configured")}
            return result
        if method == "commands.catalog":
            # The connected gateway scopes a draft to this profile. Never
            # create a conversation (or accept an unknown handle) to list it.
            sid = self._live(p) if "session_id" in p else ""
            return rpc.catalog(self.call, sid, SLASH)
        sid = self._live(p)
        params = {"session_id": sid}
        if method == "session.history":
            return {"history": rpc.history(self.call(method, params), self.media, sid)}
        if method == "subagent.tail":
            return self.call(method, {**params, "subagent_id": rpc.text(p.get("subagent_id"), 512)})
        if method == "session.info":
            with self._lock:
                info_snapshot = dict(self.sessions[sid]["info"])
            try:
                result = self.call(method, params)
            except GatewayCallError as exc:
                if not exc.drift:
                    raise
                return info_snapshot
            with self._lock:
                latest_info = dict(self.sessions[sid]["info"]) if sid in self.sessions else info_snapshot
            snapshot = {**latest_info, **rpc.pick(rpc.with_compressions(result.get("info") or result), INFO)}
            snapshot["project"] = project_kind(self.env, snapshot.get("cwd"))
            return snapshot
        if method == "session.window":
            # session.stats reports cumulative billing, not the live compressor.
            usage = self.call("session.usage", params)
            return rpc.pick(usage, "model context_used context_max context_estimated")
        if method == "session.usage":
            for verb in ("session.stats", "session.usage"):
                try:
                    return rpc.with_compressions(self.call(verb, params))
                except GatewayCallError as exc:
                    if not exc.drift:
                        raise
            with self._lock:
                usage = self.sessions[sid]["info"].get("usage")
            if usage:
                return usage
            return self.call("session.context_breakdown", params)
        if method == "approval.pending":
            # Only live, answerable server requests become controls. Raw
            # pending snapshots also contain non-actionable historical IDs.
            with self._lock:
                cards = [card for card in self.pending.values() if card["session_id"] == sid]
            return {"requests": cards}
        if method in rpc.SESSION_READS:
            return self.call(method, params)
        raise ValueError("Unsupported desktop query.")

    def _accept(self, sid, p):
        enabled = p.get("enabled")
        if type(enabled) is not bool or set(p) - {"enabled", "confirmed", "session_id"}:
            raise ValueError("Choose a session approval mode.")
        if enabled:
            if p.get("confirmed") is not True:
                raise ValueError("Confirm auto-accept for this conversation.")
            with self._lock:
                is_busy = self.sessions[sid]["info"].get("running") or any(
                    item["session_id"] == sid for item in self.pending.values()
                )
            if is_busy:
                raise ValueError("Finish the current turn and any pending decisions first.")
            if self.call("approval.pending", {"session_id": sid}).get("approvals") != []:
                raise ValueError("Check pending approvals in this conversation first.")
        result = self.call("config.set", {"session_id": sid, "key": "yolo", "value": "on" if enabled else "off"})
        if result.get("scope") != "session" or result.get("value") != ("1" if enabled else "0"):
            raise ValueError("Hermes did not confirm the session approval mode. Check it before sending.")
        # A global default can keep approvals off after the session override clears.
        self._info(sid, {"yolo": enabled})
        info = self.read("session.info", {"session_id": sid})
        return {"info": self._info(sid, info)}

    def _context(self, p, *, write):
        sid = self._live(p) if p.get("session_id") else ""
        route = (rpc.text(p.get("model"), 1024), rpc.text(p.get("provider"), 256))
        with self._lock:
            offered = dict(self.routes.get(sid, {}))
            running = bool(sid and self.sessions[sid]["info"].get("running"))
        if route not in offered or not contract.model_switch_value(*route, session=True):
            raise ValueError("Refresh models and choose a configured model.")
        model, provider = route
        # A version from another row (even in the same file) cannot confirm this edit.
        def tag(revision):
            return sha256(json.dumps([sid, provider, model, offered[route], revision]).encode()).hexdigest()

        change = None
        if write:
            if p.get("confirmed") is not True or type(p.get("tokens")) is not int:
                raise ValueError("Confirm the context window for this profile.")
            if running:
                raise ValueError("Change the context window after this turn.")
            rev = rpc.text(p.get("revision"), 256)
            raw, _, check = rev.partition(":")
            if not raw or check != tag(raw):
                raise ValueError("Reopen the model picker before applying this change.")
            change = {"tokens": p["tokens"], "revision": raw}
        result = context_settings(self.env, provider, model, offered[route], change)
        revision = result.get("revision")
        if revision:
            result["revision"] = revision + ":" + tag(revision)
        return result

    def _configure(self, sid, method, p):
        if method == "model.reasoning":
            value = p.get("effort")
            if value not in contract.REASONING_LEVELS:
                raise ValueError("Select a supported reasoning level.")
            result = self.call("config.set", {"session_id": sid, "key": "reasoning", "value": value})
            if result.get("scope", "session") != "session":
                raise ValueError("Hermes did not confirm session scope.")
            level = result.get("reasoning_effort") or result.get("value")
            if level not in contract.REASONING_LEVELS:
                raise ValueError("Hermes did not confirm the reasoning level.")
            return {"info": self._info(sid, {"reasoning_effort": level, "reasoning_effort_wire": ""})}
        route = (rpc.text(p.get("model"), 1024), rpc.text(p.get("provider"), 256))
        value = contract.model_switch_value(*route, session=True)
        with self._lock:
            allowed_routes = self.routes.get(sid, self.routes.get("", set()))
            route_ok = bool(value and route in allowed_routes)
            previous = self.confirm.pop(sid, None) if route_ok else None
        if not route_ok:
            raise ValueError("Refresh models and choose a configured model.")
        params = {"session_id": sid, "key": "model", "value": value}
        if p.get("confirm") is True:
            if previous != value:
                raise ValueError("This model confirmation expired.")
            params["confirm_expensive_model"] = True
        result = self.call("config.set", params)
        status = rpc.pick(result, "confirm_required confirm_message deferred")
        if result.get("confirm_required"):
            with self._lock:
                self.confirm[sid] = value
        elif not result.get("deferred"):
            if result.get("scope", "session") != "session" or not result.get("value"):
                raise ValueError("Hermes did not confirm the session model.")
            self._info(sid, {"model": result["value"], "provider": result.get("provider") or route[1]})
        with self._lock:
            info_snapshot = dict(self.sessions[sid]["info"])
        return {**status, "info": info_snapshot}

    def _slash(self, sid, p):
        command = rpc.text(p.get("text")).strip()
        first, *rest = command.split(maxsplit=1)
        name = first.lower().removeprefix("/")
        if not first.startswith("/") or not name:
            raise ValueError("This command is unavailable in the current desktop session.")
        if name not in SLASH:
            # Suggestions can predate session creation, a project change or
            # a skill reload. Only the current session can authorize a skill.
            commands = rpc.catalog(self.call, sid, SLASH)["commands"]
            if not any(row["skill"] and row["name"].lstrip("/").lower() == name for row in commands):
                raise ValueError("This skill is unavailable in the current desktop session.")
        try:
            result = self.call("slash.exec", {"session_id": sid, "command": command})
        except GatewayCallError as exc:
            if exc.code != contract.NOT_MINE:
                raise
            result = self.call("command.dispatch", {"session_id": sid, "name": name, "arg": rest[0] if rest else ""})
        if name not in SLASH and result.get("type") != "skill":
            raise ValueError("Hermes did not return a skill for this command.")
        if result.get("type") in ("send", "skill"):
            return self.call("prompt.submit", {"session_id": sid, "text": rpc.text(result.get("message"))})
        child = result.get("branched_session_id")
        if child:
            with self._lock:
                self.listed[child] = {"resumable": True, "cwd": self.sessions[sid]["info"].get("cwd")}
        return result

    def handle(self, method, p):
        if method in READS or method in SHOP or method in APPS:
            return self.read(method, p)
        if method == "omh.proofread":
            from omh_tools import proofread_draft

            if set(p) - {"text"}:
                raise ValueError("Unexpected proofread parameters.")
            return proofread_draft(self.env, p.get("text"))
        if method == "model.context.set":
            return self._context(p, write=True)
        if method in ("session.create", "session.resume"):
            return self._open(method, p)
        if method == "suggestions.get":
            return {"mode": self.hints.mode()}
        if method == "suggestions.set":
            return self.hints.configure(p)
        if method in ("routing.get", "routing.set"):
            with self._lock:
                session = dict(self.sessions[self._live(p)]["info"]) if p.get("session_id") else {}
            return routing(self.env, method, p, session)
        if method in ("memory.get", "memory.set", "memory.file", "memory.history", "memory.compare",
                      "memory.restore", "memory.pending", "memory.review"):
            with self._lock:
                session = dict(self.sessions[self._live(p)]["info"]) if p.get("session_id") else {}
            return memory_request(self.env, method, p, session)
        if method == "cron.manage":
            action = p.get("action")
            with self._lock:
                known_job = p.get("name") in self.jobs
            if action in ("pause", "resume") and known_job:
                params = {"action": action, "name": p["name"]}
            elif action == "add" and p.get("confirmed") is True:
                params = {"action": action, "name": rpc.text(p.get("name"), 120),
                          "schedule": rpc.text(p.get("schedule"), 200), "prompt": rpc.text(p.get("prompt"), 8000)}
            else:
                raise ValueError("Choose an automation and confirm its action.")
            result = self.call(method, params)
            if result.get("success") is False or result.get("error"):
                raise ValueError("Hermes refused the automation change.")
            return rpc.pick(result, "success job_id name")
        if method == "session.title":
            requested = rpc.text(p.get("session_id"), 512)
            new_title = rpc.text(p.get("title"), 160).strip()
            with self._lock:
                live = next((s_id for s_id, s in self.sessions.items() if requested in (s_id, s["stored_id"])), None)
                known = live is not None or requested in self.listed
            if not known:
                raise ValueError("Select a conversation from this profile.")
            target_sid = live or requested
            self.call("session.title", {"session_id": target_sid, "title": new_title})
            with self._lock:
                if live and live in self.sessions:
                    self.sessions[live]["info"]["title"] = new_title
                    stored_key = self.sessions[live]["stored_id"]
                    if stored_key in self.listed:
                        self.listed[stored_key]["title"] = new_title
                if requested in self.listed:
                    self.listed[requested]["title"] = new_title
            return {"session_id": requested, "title": new_title}
        if method == "session.delete":
            if p.get("confirmed") is not True:
                raise ValueError("Confirm deleting this conversation.")
            requested = rpc.text(p.get("session_id"), 512)
            with self._lock:
                live = next((s_id for s_id, s in self.sessions.items() if requested in (s_id, s["stored_id"])), None)
                stored_id = self.sessions[live]["stored_id"] if live else requested
                listed_row = self.listed.get(stored_id) or self.listed.get(requested)
                known = live is not None or listed_row is not None
                if not known:
                    raise ValueError("Select a conversation from this profile.")
                live_busy = bool(live and (
                    self.sessions[live]["info"].get("running")
                    or any(item["session_id"] == live for item in self.pending.values())
                ))
                listed_busy = bool(listed_row and (
                    listed_row.get("running")
                    or listed_row.get("needs_you")
                    or listed_row.get("status") in ("working", "starting", "waiting")
                ))
            if live_busy or listed_busy:
                raise ValueError("Finish active work and pending requests before deleting this conversation.")
            if live:
                if self.tasks.current == live:
                    self.tasks.handle("tasks.leave", {"session_id": live})
                try:
                    self.call("session.close", {"session_id": live})
                except (GatewayCallError, ValueError):
                    pass
                with self._lock:
                    self.sessions.pop(live, None)
            delete_params = {"session_id": stored_id}
            if p.get("discard_lost_turn") is True:
                delete_params["discard_lost_turn"] = True
            self.call("session.delete", delete_params)
            with self._lock:
                self.listed.pop(stored_id, None)
                self.listed.pop(requested, None)
            return {"deleted": True, "session_id": stored_id}
        sid = self._live(p)
        params = {"session_id": sid}
        if method == "message.react":
            with self._lock:
                running = self.sessions[sid]["info"].get("running")
            return rpc.react(self.call, sid, p, running)
        if method == "session.yolo":
            return self._accept(sid, p)
        if method in ("model.switch", "model.reasoning"):
            return self._configure(sid, method, p)
        if method == "decision":
            key = rpc.text(p.get("request_id"), 1024)
            with self._lock:
                card = self.pending.get(key)
            if not card or card["session_id"] != sid or "answer" not in p:
                raise ValueError("The decision is no longer active.")
            frame = rpc.response(card, p["answer"])
            self.client.respond(key, frame)
            with self._lock:
                self.pending.pop(key, None)
            return {"answered": True}
        if method in ("prompt.submit", "slash"):
            first = rpc.text(p.get("text")).strip().split(maxsplit=1)[0].lower()
            if first in WORKFLOWS:
                method = "tasks.command"
        with self._lock:
            has_pending = any(item["session_id"] == sid for item in self.pending.values())
        if method in ("tasks.dag.retry", "tasks.dag.continue") and has_pending:
            raise ValueError("Answer the pending request before continuing the DAG.")
        if method in ("tasks.get", "tasks.command", "tasks.leave", "tasks.draft", "tasks.dag.commands",
                      "tasks.dag.options", "tasks.dag.retry", "tasks.dag.continue",
                      "tasks.dag.pause", "tasks.dag.resume", "tasks.dag.stop_node"):
            return self.tasks.handle(method, p)
        if method in ("session.interrupt", "session.steer", "prompt.submit", "slash", "session.fork"):
            self.tasks.event("input", params)
        if method == "session.interrupt":
            return self.call(method, params)
        if method == "subagent.interrupt":
            if p.get("confirmed") is not True:
                raise ValueError("Confirm interrupting this subagent.")
            return self.call(method, {**params, "subagent_id": rpc.text(p.get("subagent_id"), 512)})
        if method == "subagent.steer":
            return self.call(
                method,
                {**params, "subagent_id": rpc.text(p.get("subagent_id"), 512), "text": rpc.text(p.get("text"))},
            )
        if method in ("session.steer", "prompt.btw"):
            return self.call(method, {**params, "text": rpc.text(p.get("text"))})
        if method == "session.fork":
            title = rpc.text(p.get("title"), 160) if p.get("title") else ""
            return self._slash(sid, {"text": f"/branch {title}".strip()})
        if method == "slash":
            return self._slash(sid, p)
        if method == "prompt.submit":
            truncate_id = p.get("truncate_before_row_id")
            if truncate_id is not None:
                if p.get("confirmed") is not True:
                    raise ValueError("Confirm rewinding this conversation before submitting.")
                with self._lock:
                    busy = bool(self.sessions[sid]["info"].get("running") or has_pending)
                if busy:
                    raise ValueError("Wait for the active turn and pending decisions to finish before rewinding.")
            return rpc.send(
                self.call,
                sid,
                p.get("text"),
                p.get("queued") is True,
                p.get("attachments", []),
                self.media,
                display_name=p.get("display_name"),
                truncate_before_row_id=truncate_id,
                confirm_truncate=p.get("confirmed") is True,
            )
        raise ValueError("Unsupported desktop action.")

    def poll(self):
        for item in self.client.poll():
            try:
                self._dispatch(item)
            except GatewayUnavailable:
                raise
            except Exception as exc:
                # poll() drains a batch. A failed projection must not discard
                # later decisions, final replies, or the disconnect sentinel.
                self.emit("error", failure(exc))

    def _dispatch(self, item):
        if isinstance(item, GatewayExited):
            raise GatewayUnavailable("Hermes disconnected.")
        if isinstance(item, ServerRequest):
            sid = item.params.get("session_id")
            card = rpc.decision(item)
            with self._lock:
                known = sid in self.sessions
            if not known or not card:
                self.client.respond(item.id, contract.server_request_treatment(item.method).decline)
                if known:
                    self.emit("notification.show", {"session_id": sid,
                              "message": "A private input request was declined. Use the Hermes TUI."})
                return
            payload = {**card, "request_id": item.id, "session_id": sid, "kind": item.method}
            with self._lock:
                self.pending[item.id] = payload
            self.tasks.event("decision", payload)
            self.emit("decision", payload)
        if isinstance(item, Event):
            sid = item.session_id
            if item.type == "connection.update" and not sid:
                return self.apps.update(item.payload)
            plugin_push = item.type in {"plugin.omh.dag.changed", "plugin.omh.kanban.changed"}
            with self._lock:
                known = sid in self.sessions if sid else True
            if sid and not known and not plugin_push:
                return
            if not sid and item.type not in {
                "cron.changed", "sessions.changed", "skills.changed", "error",
                "plugin.omh.dag.changed", "plugin.omh.kanban.changed",
            }:
                return
            if item.type == "request.cancel":
                with self._lock:
                    for key in item.payload.get("request_ids") or [item.payload.get("id")]:
                        self.pending.pop(key, None)
            payload = {**item.payload, "session_id": sid or item.payload.get("session_id") or ""}
            if plugin_push:
                if item.type == "plugin.omh.dag.changed":
                    self.tasks.event(item.type, payload)
                self.emit(item.type, payload)
                return
            if item.type == "session.title" and "title" in payload:
                payload["title"] = rpc.session_label(payload["title"])
            if item.type == "message.reaction":
                if (reaction := rpc.reaction_event(payload)) is not None:
                    self.emit(item.type, reaction)
                return
            if item.admission_id:
                payload["admission_id"] = item.admission_id
            if item.type in ("session.usage", "message.complete"):
                payload = rpc.with_compressions(payload)
            if item.type in ("error", "message.complete"):
                payload = rpc.failure_fields(payload)
            if sid and isinstance(payload.get("usage"), dict):
                with self._lock:
                    self.sessions[sid]["info"]["usage"] = payload["usage"]
            if item.type == "session.info":
                payload = {**self._info(sid, payload), "session_id": sid}
            elif item.type in ("message.start", "message.complete", "error", "session.interrupted") and sid:
                with self._lock:
                    self.sessions[sid]["info"]["running"] = item.type == "message.start"
            self.tasks.event(item.type, payload)
            if item.type in contract.HANDLED_EVENTS or item.type.startswith(("subagent.", "process.")):
                shown = self.hints.project(item.type, self.media.event(sid, item.type, payload))
                if shown is not None:
                    self.emit(item.type, shown)


def _still_starting(error):
    # A busy shared owner can close its Unix socket before a full identity
    # response. This one diagnosed transport failure is safe to retry, unlike
    # a bad ticket, an unauthorized peer or an incompatible gateway.
    return error.not_ready or any(
        line.strip() == "omh-attach: gateway inaccessible: incomplete_control_response"
        for line in error.stderr_tail
    )


def _desktop_client(spawn):
    if sys.platform == "win32":
        def background(*args, **kwargs):
            return subprocess.Popen(*args, creationflags=subprocess.CREATE_NO_WINDOW, **kwargs)
        return rpc.DesktopClient(spawn, popen=background)
    return rpc.DesktopClient(spawn)


class Bridge:
    def __init__(self, emit, environment=Environment, client=_desktop_client):
        self.emit, self.environment, self.client = emit, environment, client
        self.monitor = MachineMonitor(environment)
        self._conn_lock = threading.RLock()
        self.connection = None

    def close(self):
        with self._conn_lock:
            previous, self.connection = self.connection, None
        if previous:
            previous.close()

    def read(self, connection, method, params):
        # A profile switch can happen while this read is queued or in flight.
        with self._conn_lock:
            valid = connection is self.monitor or connection is self.connection
        if not valid:
            raise ValueError("This profile has been disconnected.")
        result = connection.read(method, params)
        with self._conn_lock:
            still_valid = connection is self.monitor or connection is self.connection
        if not still_valid:
            raise ValueError("This profile has been disconnected.")
        return result

    def handle(self, method, params):
        if method == "environment":
            return self.environment().describe()
        if method == "offline":
            from offline import LocalHistory

            env = self.environment()
            history = LocalHistory(env, params.get("profile", env.profile))
            self.close()
            with self._conn_lock:
                self.connection = history
            return history.details
        if method == "connect":
            env = self.environment()
            resolved, spawn, details = env.connect(params.get("profile", env.profile))
            self.close()
            # As in the TUI, a draining or newly-starting shared gateway
            # may not be ready within a single attachment window. Retry only
            # the handshake, never a session operation or submitted prompt.
            deadline = time.monotonic() + 120
            for attempt in range(3):
                client = self.client(spawn)
                try:
                    ready = client.start(ready_timeout=max(.1, deadline - time.monotonic()))
                    break
                except GatewayUnavailable as exc:
                    if attempt == 2 or not _still_starting(exc) or time.monotonic() + 1 >= deadline:
                        raise
                    time.sleep(.5)
            try:
                capabilities = [key for key, value in client.capabilities.items() if value is True]
                if ready.payload.get("session_authority"):
                    capabilities.append("session_authority")
                details["capabilities"] = capabilities
                details["reasoning_options"] = list(contract.REASONING_LEVELS)
                connection = Connection(client, resolved, details, self.emit)
                mode = connection.hints.mode()
            except Exception:
                client.close()
                raise
            with self._conn_lock:
                self.connection = connection
            return {**details, "suggestion_mode": mode}
        with self._conn_lock:
            conn = self.connection
        if not conn:
            raise ValueError("Connect to Hermes first.")
        return conn.handle(method, params)


def failure(exc):
    if isinstance(exc, GatewayCallError):
        return {"message": f"{exc.method}: {exc.message[:380]}", "code": exc.code}
    if isinstance(exc, GatewayTimeout):
        return {"message": f"No reply from {exc.method}. Check Hermes before retrying.", "code": "timeout"}
    if isinstance(exc, GatewayUnavailable):
        if _still_starting(exc):
            return {"message": "The local Hermes gateway did not finish connecting. Wait for it to respond, then reconnect.",
                    "code": "starting"}
        if any("install state is not writable" in line for line in exc.stderr_tail):
            return {"message": "Hermes cannot access its install state. Check the installation owner and permissions.",
                    "code": "permissions"}
        if any("No module named" in line for line in exc.stderr_tail):
            return {"message": "The Hermes interpreter is missing dependencies. Check HERMES_PYTHON and run omh doctor.",
                    "code": "dependencies"}
        return {"message": "Hermes could not attach to this profile. Check hermes gateway status and run omh doctor.",
                "code": "offline"}
    if isinstance(exc, ValueError):
        return {"message": str(exc)[:380], "code": "invalid"}
    return {"message": "The desktop adapter could not complete this request. Check the Hermes installation.",
            "code": "adapter"}


class _Reads:
    """Bound outstanding reads without making the serial lane wait for a worker."""

    def __init__(self, workers, limit):
        self.pool = ThreadPoolExecutor(max_workers=workers)
        self.slots = threading.BoundedSemaphore(limit)

    def submit(self, query, *args):
        if not self.slots.acquire(blocking=False):
            raise ValueError("Too many pending reads. Wait for an earlier request and try again.")
        try:
            future = self.pool.submit(query, *args)
        except RuntimeError:
            self.slots.release()
            raise
        future.add_done_callback(lambda _: self.slots.release())


def main():
    inbox = queue.Queue(maxsize=256)
    lock = threading.Lock()

    def write(frame):
        with lock:
            print(json.dumps(frame, ensure_ascii=True, allow_nan=False, separators=(",", ":")), flush=True)

    def emit(event, params):
        write({"event": event, "params": params})

    def receive():
        try:
            for line in sys.stdin:
                inbox.put(line)
        finally:
            inbox.put(None)

    wakeup = object()

    def wake():
        try:
            inbox.put_nowait(wakeup)
        except queue.Full:
            # A queued command already guarantees another pass through poll.
            pass

    def attach(spawn):
        client = _desktop_client(spawn)
        client.wake = wake
        return client

    bridge = Bridge(emit, client=attach)
    readers = _Reads(4, 64)
    # Keep workspace tree scans single-threaded and isolated from chat/session
    # reads so slow or TCC-checked project folders cannot saturate macOS tccd
    # or starve session reads into "Too many pending reads".
    workspace_scans = _Reads(1, 8)
    archive = _Reads(1, 16)
    # The Apps & plugins screen waits on Hermes, a package index and picture
    # hosts for minutes. Its own lanes keep that away from chats and prompts,
    # and plugin changes run one at a time. The window sends the next change
    # when the last one answered, so none waits here with its time running.
    shop_reads = _Reads(4, 32)
    shop_writes = _Reads(1, 16)
    app_actions = _Reads(4, 32)
    # Ordered non-blocking lane for mutating RPCs and fast lane for Stop/Approvals
    # so long connect/resume/memory calls never stall gateway polling or interrupts.
    commands = _Reads(1, 32)
    urgent = _Reads(2, 32)
    threading.Thread(target=receive, daemon=True).start()

    def query(connection, request_id, method, params):
        try:
            answer = bridge.read(connection, method, params)
            write({"id": request_id, "result": answer})
        except Exception as exc:
            write({"id": request_id, "error": failure(exc)})

    def execute(request_id, method, params):
        try:
            answer = bridge.handle(method, params)
            write({"id": request_id, "result": answer})
        except Exception as exc:
            write({"id": request_id, "error": failure(exc)})
        finally:
            wake()

    next_tick = 0.0
    try:
        while True:
            with bridge._conn_lock:
                conn = bridge.connection
            if isinstance(conn, Connection):
                try:
                    conn.poll()
                    if time.monotonic() >= next_tick:
                        next_tick = time.monotonic() + .25
                        conn.tasks.tick()
                except GatewayUnavailable:
                    bridge.close()
                    emit("disconnected", {})
                except Exception as exc:
                    next_tick = time.monotonic() + .25
                    emit("error", failure(exc))
            try:
                # Gateway delivery wakes this queue directly. Only the task
                # controller needs a clock while a live profile is attached.
                with bridge._conn_lock:
                    live_conn = isinstance(bridge.connection, Connection)
                timeout = max(0, next_tick - time.monotonic()) if live_conn else None
                line = inbox.get(timeout=timeout)
            except queue.Empty:
                continue
            if line is wakeup:
                continue
            if line is None:
                return
            request_id = None
            try:
                frame = json.loads(line)
                if not isinstance(frame, dict) or not isinstance(frame.get("params", {}), dict):
                    raise ValueError("Expected a JSON request.")
                request_id = frame.get("id")
                method, params = rpc.text(frame.get("method"), 64), frame.get("params", {})
                with bridge._conn_lock:
                    active_conn = bridge.connection
                if method == "environment":
                    write({"id": request_id, "result": bridge.handle(method, params)})
                elif method == "gateway.close":
                    # Keep close ordered with reads even when their quota is full.
                    archive.pool.submit(query, bridge.monitor, request_id, method, params)
                elif method in MONITOR_READS:
                    archive.submit(query, bridge.monitor, request_id, method, params)
                elif method in WORKSPACE_SCANS and active_conn:
                    workspace_scans.submit(query, active_conn, request_id, method, params)
                elif (method in SHOP_READS or method in APP_READS) and active_conn:
                    shop_reads.submit(query, active_conn, request_id, method, params)
                elif method in APP_ACTIONS and active_conn:
                    app_actions.submit(query, active_conn, request_id, method, params)
                elif method in SHOP_WRITES and active_conn:
                    shop_writes.submit(query, active_conn, request_id, method, params)
                elif method in READS and active_conn:
                    readers.submit(query, active_conn, request_id, method, params)
                elif method in URGENT and active_conn:
                    urgent.submit(execute, request_id, method, params)
                else:
                    commands.submit(execute, request_id, method, params)
            except Exception as exc:
                write({"id": request_id, "error": failure(exc)})
    finally:
        bridge.monitor.stop()
        workspace_scans.pool.shutdown(wait=False, cancel_futures=True)
        readers.pool.shutdown(wait=False, cancel_futures=True)
        shop_reads.pool.shutdown(wait=False, cancel_futures=True)
        shop_writes.pool.shutdown(wait=False, cancel_futures=True)
        app_actions.pool.shutdown(wait=False, cancel_futures=True)
        urgent.pool.shutdown(wait=True, cancel_futures=True)
        commands.pool.shutdown(wait=True, cancel_futures=True)
        try:
            bridge.close()
        finally:
            archive.pool.shutdown(wait=True, cancel_futures=True)
            bridge.monitor.close()


if __name__ == "__main__":
    main()
