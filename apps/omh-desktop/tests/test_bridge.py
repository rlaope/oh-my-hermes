"""Adapter-level tests exercise public RPCs against a deterministic gateway peer."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch, Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

from bridge import Bridge, Connection, Environment, _Reads
from environment import _workspaces
import protocol
from omh.tui.gateway import Event, GatewayCallError, GatewayTimeout, GatewayUnavailable, ServerRequest


class Peer:
    def __init__(self):
        self.inbound, self.calls, self.responses = [], [], []
        self.returned = {}
        self.closed = False
        self.count = 0

    def call(self, method, params, timeout):
        self.calls.append((method, params.copy()))
        if method in self.returned:
            result = self.returned[method]
            if isinstance(result, Exception):
                raise result
            return result
        if method == "session.create":
            self.count += 1
            return {"session_id": f"live{self.count}", "stored_session_id": f"stored{self.count}",
                    "info": {"model": "old", "provider": "local", "credential_hint": "secret"}}
        if method == "session.list":
            return {"sessions": [
                {"id": "allowed", "title": "CLI", "source": "cli"},
                {"id": "held", "title": "CLI", "source": "cli", "owner_runtime": "other"},
                {"id": "remote", "source": "telegram", "resumable": True},
                {"id": "moved", "source": "local", "created_source": "slack"},
                {"id": "no", "source": "tui", "resumable": False},
            ]}
        if method == "session.active_list":
            return {"sessions": [{"session_key": "allowed", "status": "waiting"}]}
        if method == "session.resume":
            return {"session_id": "another", "stored_session_id": params["session_id"],
                    "messages": [{"role": "assistant", "text": "hello"}]}
        if method == "session.transcript":
            return {"rows": [{"role": "user", "text": "read me"}]}
        if method == "model.options":
            return {"model": "old", "provider": "local",
                    "providers": [{"slug": "local", "models": ["old", "new"]},
                                  {"slug": "other", "models": ["new"]},
                                  {"slug": "missing", "models": ["new"], "authenticated": False}]}
        return {}

    def poll(self):
        pending, self.inbound = self.inbound, []
        return pending

    def respond(self, *args):
        self.responses.append(args)

    def close(self):
        self.closed = True


class TestBridge(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = {"HOME": str(self.root), "HERMES_HOME": str(self.root), "OMH_HOME": str(self.root / "omh")}
        self.events = []
        self.peer = Peer()
        self.conn = Connection(self.peer, env, {"profile": "default"},
                               lambda *args: self.events.append(args))
        self.addCleanup(self.conn.close)

    def call(self, method, **params):
        return self.conn.handle(method, params)

    def test_discovery_leaves_session_and_archive_engines_unloaded(self):
        # An isolated process observes the same cold import graph as the native app.
        script = """
import json, runpy, sys
ns = runpy.run_path(sys.argv[1], run_name="__main__")
print(json.dumps(sorted(sys.modules)))
tasks = ns["Tasks"](None, None, {})
snapshot = tasks.open("live", "stored", [])
print(json.dumps([snapshot["persistent"], sorted(sys.modules)]))
tasks.close()
"""
        script_path = Path(__file__).resolve().parents[1] / "adapter/bridge.py"
        env = dict(os.environ, HOME=str(self.root), HERMES_HOME=str(self.root),
                   OMH_HOME=str(self.root / "omh"))
        child = subprocess.run([sys.executable, "-I", "-B", "-c", script, str(script_path)],
                               input='{"id":1,"method":"environment"}\n', capture_output=True,
                               env=env, text=True, check=True, timeout=20)
        reply, modules, (goal, opened) = map(json.loads, child.stdout.splitlines())
        self.assertEqual(reply["result"]["profile"], "default")
        deferred = {"gateway_archive", "gateway_profiles", "offline", "task_persistent", "timeline",
                    "omh.tui.model_picker"}
        self.assertEqual(deferred.intersection(modules), set())
        self.assertIsNone(goal)
        self.assertNotIn("omh.plugin_bundle.omh.persistent_evidence", opened)
        self.assertNotIn("omh.plugin_bundle.omh.persistent", opened)

    def test_profile_discovery_never_opens_non_files(self):
        root = self.root / ".hermes"
        root.mkdir()
        for name in ("config.yaml", "active_profile"):
            path = root / name
            if hasattr(os, "mkfifo"):
                os.mkfifo(path)
            else:
                path.mkdir()
        # Guard the open itself so a regression fails rather than hanging on a FIFO.
        original = Path.open
        def guarded(path, *args, **kwargs):
            if path.parent == root and path.name in {"config.yaml", "active_profile"}:
                self.fail(f"Discovery opened {path.name}")
            return original(path, *args, **kwargs)
        with patch.object(Path, "open", guarded):
            env = Environment({"HOME": str(self.root)})
        self.assertEqual(env.profile, "default")
        self.assertFalse(env.profiles["default"]["configured"])

    def test_discovery_reports_only_the_installed_gateway_restart_obligation(self):
        import hashlib

        source = self.root / "src"
        (source / "tui_gateway").mkdir(parents=True)
        locks = self.root / "locks"
        locks.mkdir()
        env = Environment({"HOME": str(self.root), "HERMES_PYTHON_SRC_ROOT": str(source),
                           "HERMES_GATEWAY_LOCK_DIR": str(locks), "HERMES_PYTHON": sys.executable})
        key = hashlib.sha256(os.path.normcase(str(source.resolve())).encode()).hexdigest()[:16]
        (locks / "host-update-restart-other.json").write_text("foreign")
        self.assertEqual(env.describe()["gateway_restart_pending"], "")
        for marker in (locks / ("host-update-restart-" + key + ".json"),
                       locks / "host-update-restart.json", self.root / ".hermes" / "fleet_restart_pending"):
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("private host inventory")
            report = env.describe()
            self.assertTrue(report["gateway_restart_pending"])
            self.assertNotIn("private host inventory", str(report))
            marker.unlink()
            self.assertEqual(env.describe()["gateway_restart_pending"], "")

        env.env.pop("HERMES_GATEWAY_LOCK_DIR")
        env.env["XDG_STATE_HOME"] = str(self.root / "state")
        xdg = self.root / "state" / "hermes" / "gateway-locks"
        xdg.mkdir(parents=True)
        (xdg / "host-update-restart.json").write_text("legacy")
        self.assertTrue(env.describe()["gateway_restart_pending"])
        env.env["HERMES_GATEWAY_LOCK_DIR"] = str(locks)
        self.assertEqual(env.describe()["gateway_restart_pending"], "")

    def test_profile_discovery_and_path_validation(self):
        root = self.root / ".hermes"
        named = root / "profiles/work"
        named.mkdir(parents=True)
        (root / "active_profile").write_text("work")
        (root / "profiles/other").symlink_to(self.root, target_is_directory=True)
        (root / "config.yaml").write_text("model: example\n")
        (named / "config.yaml").write_text("model:\n  default: local-1\n  provider: custom\nkey: password\n")
        source = self.root / "src"
        (source / "tui_gateway").mkdir(parents=True)
        env = Environment({"HOME": str(self.root), "HERMES_PYTHON_SRC_ROOT": str(source),
                           "HERMES_PYTHON": sys.executable, "HERMES_YOLO_MODE": "1",
                           "HERMES_TUI_GATEWAY_URL": "private", "HERMES_TUI_SKILLS": "old",
                           "HERMES_CWD": str(self.root), "TERMINAL_CWD": str(self.root)})
        discovery = env.describe()
        self.assertEqual(["default", "work"], [p["name"] for p in discovery["profiles"]])
        self.assertNotIn("password", json.dumps(discovery))
        self.assertEqual(discovery["profile"], "work")
        _, spawn, info = env.connect("work")
        self.assertEqual(discovery["cwd"], "")
        self.assertEqual(info["cwd"], "")
        self.assertNotIn("HERMES_CWD", spawn.env)
        self.assertNotIn("TERMINAL_CWD", spawn.env)
        self.assertEqual(info["model"], "local-1")
        self.assertEqual(info["provider"], "custom")
        self.assertEqual(spawn.env["HERMES_HOME"], str(named))
        self.assertEqual(spawn.env["HERMES_DISABLE_LAZY_INSTALLS"], "1")
        self.assertNotIn("HERMES_YOLO_MODE", spawn.env)
        self.assertNotIn("HERMES_TUI_GATEWAY_URL", spawn.env)
        self.assertNotIn("HERMES_TUI_SKILLS", spawn.env)
        for bad in ("../work", "other", "missing"):
            with self.assertRaises(ValueError):
                env.connect(bad)

    def test_project_is_an_explicit_per_chat_choice(self):
        invalid = [{}, {"cwd": str(self.root)}, {"project": "folder"}, {"project": "none", "cwd": str(self.root)},
                   {"project": "folder", "cwd": "."}, {"project": "folder", "cwd": str(self.root / "missing")},
                   {"project": "default", "cwd": str(self.root)}]
        for params in invalid:
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.call("session.create", **params)
        self.assertFalse(self.peer.calls)
        self.assertFalse(_workspaces(self.conn.env).exists())
        selected = self.call("session.create", project="folder", cwd=str(self.root))
        self.assertEqual(self.peer.calls[-1], ("session.create", {"cwd": str(self.root), "cols": 140}))
        self.assertEqual(selected["info"]["project"], "folder")
        first = self.call("session.create", project="none")
        second = self.call("session.create", project="none")
        self.assertNotEqual(first["info"]["cwd"], second["info"]["cwd"])
        for item in (first, second):
            self.assertEqual(item["info"]["project"], "none")
            workspace = Path(item["info"]["cwd"])
            self.assertTrue(workspace.is_relative_to(_workspaces(self.conn.env)))
            if sys.platform != "win32":
                self.assertEqual(workspace.stat().st_mode & 0o777, 0o700)
            self.assertEqual(list(workspace.iterdir()), [])
        self.assertEqual(self.peer.calls[-1][1]["cwd"], second["info"]["cwd"])
        with self.assertRaises(ValueError):
            self.call("session.create")
        self.peer.returned["session.create"] = {"session_id": "mismatch", "info": {"cwd": str(self.root)}}
        with self.assertRaisesRegex(ValueError, "different working directory"):
            self.call("session.create", project="none")
        with self.assertRaises(ValueError):
            self.call("prompt.submit", session_id="mismatch", text="blocked")

    def test_scratch_storage_cannot_follow_a_link_to_a_project(self):
        project = self.root / "project"
        project.mkdir()
        support = _workspaces(self.conn.env).parent.parent
        support.mkdir(parents=True)
        (support / "dev.ohmyhermes.desktop").symlink_to(project, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.call("session.create", project="none")
        self.assertFalse(self.peer.calls)
        self.assertEqual(list(project.iterdir()), [])

    def test_resume_uses_saved_workspace_even_if_another_is_requested(self):
        project = self.root / "existing"
        project.mkdir()
        scratch = self.call("session.create", project="none")["info"]["cwd"]
        self.peer.returned["session.list"] = {"sessions": [
            {"id": "work", "source": "cli", "cwd": str(project)},
            {"id": "chat", "source": "cli", "cwd": scratch},
        ]}
        rows = self.call("session.list")["sessions"]
        self.assertEqual([row["project"] for row in rows], ["folder", "none"])
        for sid, cwd, kind in (("work", str(project), "folder"), ("chat", scratch, "none")):
            resumed = self.call("session.resume", session_id=sid, project="folder", cwd=str(self.root))
            self.assertEqual(resumed["info"]["cwd"], cwd)
            self.assertEqual(resumed["info"]["project"], kind)
            self.assertEqual(self.peer.calls[-1], ("session.resume", {"session_id": sid, "cols": 140}))

    def test_authority_and_read_only_history(self):
        with self.assertRaises(ValueError):
            self.call("session.resume", session_id="allowed")
        items = self.call("session.list")["sessions"]
        self.assertEqual(["allowed", "held", "no"], [item["id"] for item in items])
        self.assertEqual([True, False, False], [item["resumable"] for item in items])
        self.assertTrue(items[0]["needs_you"])
        for name in ("held", "remote", "moved", "no", "invented"):
            with self.assertRaises(ValueError):
                self.call("session.resume", session_id=name)
        self.assertEqual(self.call("session.transcript", session_id="held")["history"][0]["content"], "read me")
        self.assertEqual(self.peer.calls[-1][1]["order"], "latest")
        result = self.call("session.resume", session_id="allowed")
        self.assertEqual(result["session_id"], "another")
        self.assertEqual(result["stored_id"], "allowed")
        self.assertEqual(result["history"][0]["content"], "hello")
        for method in ("prompt.submit", "session.interrupt", "session.steer", "session.usage"):
            with self.assertRaises(ValueError):
                self.call(method, session_id="allowed", text="no")
        with self.assertRaises(ValueError):
            self.call("shell.exec", session_id="another", command="echo blocked")

    def test_sidebar_recovers_only_local_visible_folders_without_resuming_or_granting_access(self):
        scratch = self.call("session.create", project="none")["info"]["cwd"]
        selected = str(self.root / "project")
        db = sqlite3.connect(self.root / "state.db")
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, created_source TEXT,
                                   message_count INTEGER, hidden INTEGER, cwd TEXT);
            CREATE TABLE messages (session_id TEXT);
        """)
        rows = [
            ("chat", "tui", 0, scratch), ("repo", "cli", 0, selected),
            ("private", "tui", 1, "/hidden"), ("messenger", "telegram", 0, "/messenger"),
            ("gateway", "tui", 0, "/stale"), ("legacy", "tui", 0, None),
            ("malformed", "tui", 0, "not/absolute"), ("unlisted", "tui", 0, "/unlisted"),
        ]
        for sid, source, hidden, cwd in rows:
            db.execute("INSERT INTO sessions VALUES (?, 'local', ?, 1, ?, ?)", (sid, source, hidden, cwd))
            db.execute("INSERT INTO messages VALUES (?)", (sid,))
        db.commit()
        listed = [{"id": row[0], "source": "local"} for row in rows[:-1]]
        listed[4]["cwd"] = "/moved"
        self.peer.returned["session.list"] = {"sessions": listed}
        self.peer.calls.clear()
        actual = self.call("session.list")["sessions"]
        self.assertEqual([(s["project"], s["cwd"]) for s in actual], [
            ("none", scratch), ("folder", selected), ("", ""), ("", ""), ("folder", "/moved"),
            ("", ""), ("", ""),
        ])
        self.assertEqual([verb for verb, _ in self.peer.calls], ["session.list", "session.active_list"])
        with self.assertRaises(ValueError):
            self.call("session.resume", session_id="unlisted")
        resumed = self.call("session.resume", session_id="repo")
        self.assertFalse(resumed["info"].get("cwd"))
        self.assertEqual(self.peer.calls[-1], ("session.resume", {"session_id": "repo", "cols": 140}))

    def test_active_draft_fills_missing_folder_even_without_a_persisted_row(self):
        live = self.call("session.create", project="none")
        self.peer.returned["session.list"] = {"sessions": [
            {"id": live["stored_id"], "source": "local"}, {"id": "unknown", "source": "local"},
        ]}
        first, second = self.call("session.list")["sessions"]
        self.assertEqual((first["project"], first["cwd"]), ("none", live["info"]["cwd"]))
        self.assertEqual((second["project"], second["cwd"]), ("", ""))

    def test_session_scoped_model_guard_and_reasoning(self):
        options = self.call("model.options")
        self.assertEqual(len([m for m in options["models"] if m["model"] == "new"]), 2)
        first = self.call("session.create", project="folder", cwd=str(self.root))
        self.assertNotIn("credential_hint", first["info"])
        sid = first["session_id"]
        second = self.call("session.create", project="folder", cwd=str(self.root))["session_id"]
        for model, provider in (("new", "missing"), ("--global", "other"), ("new bad", "other")):
            with self.assertRaises(ValueError):
                self.call("model.switch", session_id=sid, model=model, provider=provider)
        p = {"session_id": sid, "model": "new", "provider": "other"}
        self.peer.returned["config.set"] = {"confirm_required": True, "confirm_message": "Higher price."}
        ask = self.call("model.switch", **p)
        self.assertEqual(ask["info"]["model"], "old")
        self.assertTrue(ask["confirm_required"])
        self.peer.returned["config.set"] = {"value": "new", "provider": "other", "scope": "session"}
        switched = self.call("model.switch", confirm=True, **p)
        self.assertEqual(switched["info"]["provider"], "other")
        self.assertEqual(self.peer.calls[-1], ("config.set", {
            "session_id": sid, "key": "model", "value": "new --provider other --session",
            "confirm_expensive_model": True}))
        with self.assertRaises(ValueError):
            self.call("model.switch", confirm=True, **p)
        self.assertEqual(self.call("session.info", session_id=second)["model"], "old")
        self.peer.returned["config.set"] = {"value": "low", "scope": "session"}
        self.call("model.reasoning", session_id=sid, effort="low")
        self.assertEqual(self.peer.calls[-1][1], {"key": "reasoning", "value": "low", "session_id": sid})
        with self.assertRaises(ValueError):
            self.call("model.reasoning", session_id=sid, effort="show")

    @patch("bridge.context_settings")
    def test_context_edit_requires_a_fresh_offered_profile_route_and_confirmation(self, settings):
        settings.side_effect = lambda *a: {"revision": "c" * 64, "editable": True, "maximum": 872000}
        target = {"model": "gpt-6-sol-900k", "provider": "openai-codex"}
        self.peer.returned["model.options"] = {
            "providers": [{"slug": target["provider"], "models": [target["model"], "second"],
                           "capabilities": {target["model"]: {"context_window": 872000}}}]}
        with self.assertRaises(ValueError):
            self.call("model.context", **target)
        self.call("model.options")
        details = self.call("model.context", **target)
        settings.assert_called_once_with(self.conn.env, target["provider"], target["model"], 872000, None)
        change = {**target, "revision": details["revision"], "confirmed": True, "tokens": 128000}
        sid = self.call("session.create", project="folder", cwd=str(self.root))["session_id"]
        self.call("model.options", session_id=sid)
        for invalid in ({"model": "second"}, {"confirmed": 1}, {"tokens": True}, {"session_id": sid},
                        {"session_id": "stale"}, {"model": "missing"}, {"provider": "ghost"}):
            with self.assertRaises(ValueError):
                self.call("model.context.set", **{**change, **invalid})
        self.assertEqual(settings.call_count, 1)
        self.call("model.context.set", **change)
        settings.assert_called_with(self.conn.env, target["provider"], target["model"], 872000,
                                    {"revision": "c" * 64, "tokens": 128000})
        live = self.call("model.context", session_id=sid, **target)
        self.conn.sessions[sid]["info"]["running"] = True
        with self.assertRaisesRegex(ValueError, "after this turn"):
            self.call("model.context.set", **{**change, "revision": live["revision"], "session_id": sid})
        self.peer.returned["model.options"] = {"providers": []}
        self.call("model.options")
        with self.assertRaises(ValueError):
            self.call("model.context.set", **change)

    def test_session_accept_checks_the_actual_handle_confirmation_and_returned_scope(self):
        sid = self.call("session.create", project="folder", cwd=str(self.root))["session_id"]
        second = self.call("session.create", project="folder", cwd=str(self.root))["session_id"]
        self.peer.returned["approval.pending"] = {"approvals": []}
        self.peer.returned["config.set"] = {"value": "1", "scope": "session"}
        for rejected in (
            {"enabled": True}, {"enabled": 1, "confirmed": True},
            {"enabled": True, "confirmed": True, "scope": "global"},
        ):
            with self.assertRaises(ValueError):
                self.call("session.yolo", session_id=sid, **rejected)
        with self.assertRaises(ValueError):
            self.call("session.yolo", session_id="stale", enabled=True, confirmed=True)
        self.peer.returned["approval.pending"] = {"approvals": [{"id": "review-me"}]}
        with self.assertRaisesRegex(ValueError, "pending"):
            self.call("session.yolo", session_id=sid, enabled=True, confirmed=True)
        self.assertFalse(any(m == "config.set" for m, _ in self.peer.calls))
        self.peer.returned["approval.pending"] = {"approvals": []}
        result = self.call("session.yolo", session_id=sid, enabled=True, confirmed=True)
        self.assertTrue(result["info"]["yolo"])
        self.assertIn(("config.set", {"session_id": sid, "key": "yolo", "value": "on"}), self.peer.calls)
        self.assertFalse(self.call("session.info", session_id=second).get("yolo"))
        self.peer.returned["config.set"] = {"value": "0", "scope": "global"}
        with self.assertRaisesRegex(ValueError, "confirm"):
            self.call("session.yolo", session_id=sid, enabled=False)
        self.peer.returned["config.set"] = {"value": "0", "scope": "session"}
        self.assertFalse(self.call("session.yolo", session_id=sid, enabled=False)["info"]["yolo"])

    def test_default_controls_filter_all_other_profile_data(self):
        self.peer.returned["config.get"] = {"value": "high", "token": "private"}
        self.assertEqual(self.call("session.defaults"), {"reasoning_effort": "high"})
        self.peer.returned["config.get"] = {"value": "off"}
        self.assertEqual(self.call("session.defaults"), {"approval_mode": "off"})

    def test_react_persists_only_an_exact_assistant_row_and_projects_authoritative_state(self):
        sid = self.call("session.create", project="none")["session_id"]
        thumb = {"author": "user", "emoji": "👍", "at": 123, "seen": True}
        agent = {"author": "agent", "emoji": "❤️"}
        metadata = {"reactions": [{**thumb, "extra": "private"}, agent], "internal": "private"}
        self.peer.returned["session.history"] = {"messages": [
            {"role": "assistant", "row_id": 7, "text": "Earlier", "timestamp": 123, "display_metadata": metadata},
            {"role": "user", "row_id": 8, "text": "Next"},
            {"role": "assistant", "_row_id": 9, "text": "Later"},
        ]}
        history = self.call("session.history", session_id=sid)["history"]
        self.assertEqual(history[0], {"role": "assistant", "row_id": 7, "content": "Earlier", "timestamp": 123,
                                      "reactions": [thumb, agent]})
        self.assertEqual(history[-1]["row_id"], 9)
        for target, row_id, emoji in [({"row_id": 7}, 7, "👎"), ({"row_id": 7}, 7, None),
                                      ({"latest_text": "Later"}, 9, "👍")]:
            answer = {"row_id": row_id, "reactions": [{"author": "user", "emoji": emoji}] if emoji else []}
            self.peer.returned["message.react"] = {**answer, "other": "private"}
            self.assertEqual(self.call("message.react", session_id=sid, emoji=emoji, **target), answer)
            self.assertEqual(self.peer.calls[-2:], [("session.history", {"session_id": sid}),
                ("message.react", {"session_id": sid, "row_id": row_id, "emoji": emoji, "author": "user"})])

    def test_react_rejects_unbound_stale_ambiguous_and_unauthorized_targets(self):
        sid = self.call("session.create", project="none")["session_id"]
        messages = [{"role": "user", "row_id": 1, "text": "Hello"},
                    {"role": "assistant", "row_id": 2, "text": "Done"}]
        self.peer.returned["session.history"] = {"messages": messages}
        valid = {"session_id": sid, "row_id": 2, "emoji": "👍"}
        for changed in ({"session_id": "foreign"}, {"emoji": "❤️"}, {"author": "agent"}, {"latest_text": "Done"},
                        {"newest_role": "assistant"}, {"row_id": 1}, {"row_id": 3}, {"row_id": False},
                        {"row_id": 2.0}, {"row_id": 2**53}, {"row_id": None}):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                self.call("message.react", **{**valid, **changed})
        with self.assertRaises(ValueError):
            self.call("message.react", session_id=sid, row_id=2)
        latest = {"session_id": sid, "latest_text": "Done", "emoji": "👍"}
        for role, body in (("assistant", "New"), ("user", "Continue"), ("assistant", "Done")):
            messages.append({"role": role, "row_id": 3, "text": body})
            with self.assertRaises(ValueError):
                self.call("message.react", **latest)
            messages.pop()
        self.conn.sessions[sid]["info"]["running"] = True
        with self.assertRaises(ValueError):
            self.call("message.react", **latest)
        self.assertNotIn("message.react", [m for m, _ in self.peer.calls])

    def test_reaction_receipts_events_and_legacy_gateway(self):
        sid = self.call("session.create", project="none")["session_id"]
        receipt = {"row_ids": [8, 9], "complete": True, "final_assistant_row_id": 9}
        update = {"role": "assistant", "row_id": 9, "reactions": [{"author": "agent", "emoji": "❤️"}]}
        self.peer.inbound = [Event("message.complete", sid, {"text": "Hi", "persisted_turn": receipt}),
                             Event("message.reaction", "other", update),
                             Event("message.reaction", sid, {**update, "row_id": False}),
                             Event("message.reaction", sid, {**update, "extra": "private"})]
        self.conn.poll()
        self.assertEqual(self.events[0][1]["persisted_turn"], receipt)
        self.assertEqual(self.events[1:], [("message.reaction", {**update, "session_id": sid})])
        self.peer.returned["session.history"] = {"messages": [update]}
        for response in ({}, {"row_id": 8, "reactions": []}, {"row_id": 9, "reactions": [{}]},
                         GatewayCallError("message.react", -32601, "unknown")):
            self.peer.returned["message.react"] = response
            with self.assertRaisesRegex(ValueError, "Hermes"):
                self.call("message.react", session_id=sid, row_id=9, emoji="👍")
        self.assertEqual([m for m, _ in self.peer.calls].count("message.react"), 4)

    def test_compaction_counters_use_only_observed_usage_in_this_session(self):
        self.call("session.list")
        self.peer.returned["session.resume"] = {"session_id": "live", "info": {"usage": {"compressions": 0}}}
        resumed = self.call("session.resume", session_id="allowed")
        self.assertEqual(resumed["info"]["usage"]["compressions"], 0)
        sid = resumed["session_id"]
        self.peer.inbound = [
            Event("status.update", sid, {"kind": "compacting", "text": "Compacting"}),
            Event("session.usage", "other", {"usage": {"compressions": 99}}),
            Event("session.usage", sid, {"compression_count": 1}),
            Event("session.info", sid, {"usage": {"compressions": 2, "context_max": 32}}),
            Event("message.complete", sid, {"usage": {"compressions": 3}, "compression_count": 40}),
        ]
        self.conn.poll()
        self.assertEqual(self.events[0][1]["kind"], "compacting")
        self.assertEqual([entry[1]["usage"]["compressions"] for entry in self.events[1:]], [1, 2, 3])
        self.assertEqual(self.events[2][1]["usage"]["context_max"], 32)
        self.assertEqual(self.call("session.info", session_id=sid)["usage"], {"compressions": 3})
        self.peer.returned["session.stats"] = {"total_tokens": 900, "compression_count": 3}
        self.assertEqual(self.call("session.usage", session_id=sid)["usage"], {"compressions": 3})
        for invalid in (-1, True, "4", 1.5, 2**53, None):
            self.peer.inbound = [Event("session.usage", sid, {"usage": {"compressions": invalid, "context_max": 32},
                                                            "compression_count": invalid})]
            self.conn.poll()
            self.assertEqual(self.events[-1][1], {"session_id": sid, "usage": {"context_max": 32}})

    def test_limit_errors_keep_only_bounded_diagnostics_and_preserve_partial_reply(self):
        sid = self.call("session.create", project="none")["session_id"]
        surface = {"code": "usage_window", "retryable": False, "layer": "billing", "resets_at": 1900000000.5,
                   "tools_may_have_run": True, "usage_limit": {"resets_at_ms": 1900000000500}}
        self.peer.inbound = [
            Event("message.complete", sid, {"status": "error", "partial": True, "text": "Visible",
                  "error": "Usage limit reached", "failure_reason": "billing",
                  "error_surface": {**surface, "org_id": "private", "billing_url": "private",
                                    "usage_limit": {**surface["usage_limit"], "suggestions": ["private"]}}}),
            Event("error", sid, {"error": {"response": {"status": 429, "headers": "private",
                  "data": {"error": {"code": "insufficient_quota", "request": "private"}}}}}),
            Event("error", sid, {"error_surface": {"resets_at": True, "code": "x" * 101,
                  "usage_limit": {"resets_at_ms": -1}}, "error": "x" * 4096}),
        ]
        self.conn.poll()
        complete, nested, malformed = [e[1] for e in self.events]
        self.assertEqual(complete["error_surface"], surface)
        self.assertEqual(complete["failure_reason"], "billing")
        self.assertEqual(complete["text"], "Visible")
        self.assertTrue(complete["partial"])
        self.assertEqual(nested["error"], {"response": {"status": 429,
                                                        "data": {"error": {"code": "insufficient_quota"}}}})
        self.assertFalse(malformed["error_surface"])
        self.assertEqual(len(malformed["error"]), 2048)
        self.assertNotIn("private", json.dumps(self.events))

    def test_resume_retained_failure_excludes_raw_inflight_and_never_resends(self):
        self.call("session.list")
        failure = {"status": "error", "error": "Unable to continue", "recoverable": True,
                   "error_surface": {"code": "rate_limit", "retryable": True}}
        inflight = {**failure, "user": "private", "assistant": "private", "display_metadata": {"key": "private"}}
        self.peer.returned["session.resume"] = {"session_id": "active", "inflight": inflight,
                                                "messages": [{"role": "user", "text": "Visible"}]}
        resumed = self.call("session.resume", session_id="allowed")
        self.assertEqual(resumed["inflight"], failure)
        self.assertNotIn("private", json.dumps(resumed))
        self.assertNotIn("prompt.submit", [verb for verb, _ in self.peer.calls])
        self.assertEqual(protocol.failed_inflight({"running": True, "inflight": inflight}), {})
        self.assertEqual(protocol.failed_inflight({"inflight": {"status": "running", "user": "private"}}), {})

    def test_admission_unknown_is_never_replayed(self):
        sid = self.call("session.create", project="folder", cwd=str(self.root))["session_id"]
        self.peer.returned["prompt.submit"] = GatewayTimeout("prompt.submit", 60)
        with self.assertRaises(GatewayTimeout):
            self.call("prompt.submit", session_id=sid, text="only once")
        self.conn.poll()
        self.assertEqual([m for m, _ in self.peer.calls].count("prompt.submit"), 1)
        self.peer.inbound = [Event("message.delta", "wrong", {"text": "other profile"}),
                             Event("message.delta", sid, {"text": "this turn"}, "admitted")]
        self.conn.poll()
        self.assertEqual(self.events, [("message.delta", {"text": "this turn", "session_id": sid,
                                                           "admission_id": "admitted"})])

    def test_only_answer_current_requests_once(self):
        sid = self.call("session.create", project="folder", cwd=str(self.root))["session_id"]
        self.peer.inbound = [
            ServerRequest("a", "approval", {"session_id": sid, "command": "inspect",
                                             "choices": ["once", "always"]}),
            ServerRequest("b", "clarify", {"session_id": sid, "questions": [
                {"qid": "one", "question": "Pick", "multi_select": True, "choices": ["x", "y"]},
                {"qid": "two", "question": "What else?"}]}),
            ServerRequest("c", "secret", {"session_id": sid}),
        ]
        self.conn.poll()
        self.assertEqual(len(self.call("approval.pending", session_id=sid)["requests"]), 2)
        self.assertEqual(self.peer.responses, [("c", {"result": {"value": ""}})])
        with self.assertRaises(ValueError):
            self.call("decision", session_id=sid, request_id="a", answer="always")
        self.call("decision", session_id=sid, request_id="a", answer="once")
        self.assertEqual(self.peer.responses[-1], ("a", {"result": {"choice": "once"}}))
        with self.assertRaises(ValueError):
            self.call("decision", session_id=sid, request_id="a", answer="once")
        self.call("decision", session_id=sid, request_id="b", answer={"one": ["x", "y"], "two": "more"})
        self.assertEqual(json.loads(self.peer.responses[-1][1]["result"]["answers"]["one"]), ["x", "y"])
        self.peer.inbound = [ServerRequest("d", "approval", {"session_id": sid, "command": "inspect"}),
                             Event("request.cancel", sid, {"id": "d"})]
        self.conn.poll()
        with self.assertRaises(ValueError):
            self.call("decision", session_id=sid, request_id="d", answer="once")

    def test_rejected_images_get_unstaged(self):
        sid = self.call("session.create", project="folder", cwd=str(self.root))["session_id"]
        path = self.root / "image.png"
        path.write_bytes((Path(__file__).resolve().parents[1] / "src-tauri/icons/32x32.png").read_bytes())
        self.peer.returned["image.attach"] = {"path": "/staged/image.png"}
        self.peer.returned["prompt.submit"] = GatewayCallError("prompt.submit", 4000, "refused")
        with self.assertRaises(GatewayCallError):
            self.call("prompt.submit", session_id=sid, text="inspect", attachments=[str(path)])
        self.assertEqual(self.peer.calls[-1], ("image.detach", {"session_id": sid, "path": "/staged/image.png"}))

    def test_the_end_of_an_app_connection_reaches_the_shop_and_not_the_window(self):
        ended = {"op_id": "op", "settled": True, "settled_by": "all_resolved", "owner": {"type": "account"},
                 "targets": [{"name": "gmail", "state": "connected"}]}
        self.peer.inbound = [Event("connection.update", None, ended), Event("connection.update", "", {**ended, "op_id": "two"})]
        self.conn.poll()
        self.assertEqual(set(self.conn.apps._ended), {"op", "two"})
        self.assertEqual(self.events, [])

    def test_the_plugin_catalog_is_a_separate_explicit_read_without_custom_sources(self):
        with patch("shop.plugin_shop", return_value={"plugins": [], "source": "unavailable"}) as shop:
            self.call("plugins.list")
            self.call("commands.catalog")
            for params in ({"action": "install"}, {"url": "https://example.org"}, {"profile": "other"}):
                with self.assertRaises(ValueError):
                    self.call("plugins.catalog", **params)
            shop.assert_not_called()
            self.peer.calls.clear()
            self.assertEqual(self.call("plugins.catalog")["source"], "unavailable")
            shop.assert_called_once_with(self.conn.env, cached=False)
            self.assertEqual(self.peer.calls, [])

    def test_draft_catalog_lists_profile_skills_without_creating_or_authorizing_a_session(self):
        pairs = [["/status", "Status"], ["/yolo", "Bypass"], ["/project-skill", "Read project"]]
        self.peer.returned["commands.catalog"] = {"pairs": pairs, "skills": {"/project-skill": {}}}
        result = self.call("commands.catalog")
        self.assertEqual(result["pairs"], [tuple(pairs[0]), tuple(pairs[2])])
        self.assertEqual(result["commands"], [
            {"name": "/status", "description": "Status", "skill": False},
            {"name": "/project-skill", "description": "Read project", "skill": True},
        ])
        self.assertEqual(self.peer.calls, [("commands.catalog", {})])
        with self.assertRaises(ValueError):
            self.call("commands.catalog", session_id="unknown")
        with self.assertRaises(ValueError):
            self.call("slash", text="/project-skill inspect")
        self.assertEqual(len(self.peer.calls), 1)

    def test_first_turn_skill_checks_the_live_project_before_submitting_the_hermes_message(self):
        sid = self.call("session.create", project="folder", cwd=str(self.root))["session_id"]
        self.peer.returned["commands.catalog"] = {"pairs": [["/review-notes", "Inspect"]],
                                                  "skills": {"/review-notes": {}}}
        self.peer.returned["slash.exec"] = {"type": "skill", "message": "instructions and task"}
        self.peer.returned["prompt.submit"] = {"status": "started"}
        result = self.call("slash", session_id=sid, text="/review-notes Read the notes")
        self.assertEqual(result["status"], "started")
        self.assertEqual(self.peer.calls[-3:], [
            ("commands.catalog", {"session_id": sid}),
            ("slash.exec", {"session_id": sid, "command": "/review-notes Read the notes"}),
            ("prompt.submit", {"session_id": sid, "text": "instructions and task"}),
        ])
        self.peer.returned["slash.exec"] = {"type": "send", "message": "other command"}
        with self.assertRaises(ValueError):
            self.call("slash", session_id=sid, text="/review-notes Read the notes")
        self.assertEqual(self.peer.calls[-1][0], "slash.exec")

    def test_session_catalog_overrides_stale_profile_suggestions_and_rejects_collisions(self):
        pair = ["/check", "Inspect"]
        self.peer.returned["commands.catalog"] = {"pairs": [pair], "skills": {"/check": {}}}
        self.assertTrue(self.call("commands.catalog")["commands"][0]["skill"])
        sid = self.call("session.create", project="none")["session_id"]
        self.assertTrue(self.call("commands.catalog", session_id=sid)["commands"][0]["skill"])
        for result in ({"pairs": [pair]}, {"pairs": [pair], "skills": {}},
                       {"pairs": [pair], "categories": [{"pairs": [pair]}], "skills": {"/check": {}}}):
            with self.subTest(catalog=result):
                self.peer.returned["commands.catalog"] = result
                with self.assertRaises(ValueError):
                    self.call("slash", session_id=sid, text="/check read")
                self.assertEqual(self.peer.calls[-1], ("commands.catalog", {"session_id": sid}))
        self.assertNotIn("slash.exec", [m for m, _ in self.peer.calls])

    def test_filtered_skills_branch_and_side_question(self):
        sid = self.call("session.create", project="folder", cwd=str(self.root))["session_id"]
        builtins = [["/status", "check"], ["/yolo", "bypass"], ["/model", "switch"]]
        self.peer.returned["commands.catalog"] = {"pairs": [*builtins, ["/project-skill", "Read project"]],
                                                 "categories": [{"pairs": builtins}]}
        commands = self.call("commands.catalog", session_id=sid)
        self.assertEqual([c["name"] for c in commands["commands"]], ["/status", "/project-skill"])
        with self.assertRaises(ValueError):
            self.call("slash", session_id=sid, text="/yolo")
        self.peer.returned["slash.exec"] = {"branched_session_id": "child", "type": "exec"}
        self.call("session.fork", session_id=sid, title="copy")
        self.assertEqual(self.peer.calls[-1], ("slash.exec", {"session_id": sid, "command": "/branch copy"}))
        self.assertEqual(self.call("session.resume", session_id="child")["stored_id"], "child")
        self.call("prompt.btw", session_id=sid, text="explain")
        self.assertEqual(self.peer.calls[-1], ("prompt.btw", {"session_id": sid, "text": "explain"}))

    def test_gateway_wakes_the_adapter_once_per_batch_and_on_exit(self):
        from omh.tui.gateway import GatewayExited, Response

        client = protocol.DesktopClient(None)
        client.wake = Mock()
        client._deliver(Response(1, {}, None))
        client.wake.assert_not_called()
        events = [Event("message.delta", "live", {"text": str(i)}) for i in range(100)]
        for event in events:
            client._deliver(event)
        client.wake.assert_called_once_with()
        self.assertEqual(client.poll(), events)
        client._deliver(GatewayExited(0))
        self.assertEqual(client.wake.call_count, 2)
        self.assertEqual(client.poll(), [GatewayExited(0)])

    def test_workspace_scan_stops_inside_an_oversized_directory(self):
        for i in range(6):
            (self.root / f"visible{i}").write_text("text")
        with patch("environment._SCAN_LIMIT", 3):
            result = self.call("workspace.files", project="folder", cwd=str(self.root))
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["files"]), 3)

    def test_workspace_scan_skips_build_outputs_and_respects_time_budget(self):
        (self.root / "src").mkdir()
        (self.root / "src" / "keep.py").write_text("ok")
        for skipped in ("build", "dist", "out", "coverage"):
            folder = self.root / skipped
            folder.mkdir()
            (folder / "artifact.txt").write_text("generated")
        result = self.call("workspace.files", project="folder", cwd=str(self.root))
        self.assertEqual([row["path"] for row in result["files"]], ["src/keep.py"])
        self.assertFalse(result["truncated"])

        with patch("environment._FILES_BUDGET_S", 0.0):
            timed = self.call("workspace.files", project="folder", cwd=str(self.root))
        self.assertTrue(timed["truncated"])
        self.assertEqual(timed["files"], [])

    def test_workspace_scans_are_isolated_from_general_reads(self):
        from bridge import READS, WORKSPACE_SCANS

        self.assertEqual(WORKSPACE_SCANS, frozenset({"workspace.files", "workspace.grep"}))
        self.assertTrue(WORKSPACE_SCANS.issubset(READS))
        self.assertNotIn("session.list", WORKSPACE_SCANS)
        self.assertNotIn("session.info", WORKSPACE_SCANS)

    def test_reads_release_capacity_and_never_run_for_a_detached_profile(self):
        lane = _Reads(1, 2)
        gate = threading.Event()
        self.addCleanup(lane.pool.shutdown)
        self.addCleanup(gate.set)
        lane.submit(gate.wait, 5)
        lane.submit(gate.wait, 5)
        with self.assertRaisesRegex(ValueError, "pending reads"):
            lane.submit(gate.wait, 5)
        gate.set()
        lane.pool.submit(lambda: None).result(timeout=3)
        done = threading.Event()
        lane.submit(done.set)
        self.assertTrue(done.wait(3))
        bridge = Bridge(lambda *args: None)
        stale = Mock()
        with self.assertRaisesRegex(ValueError, "disconnected"):
            bridge.read(stale, "session.list", {})
        stale.read.assert_not_called()
        bridge.connection = stale
        stale.read.side_effect = lambda *_: bridge.close()
        with self.assertRaisesRegex(ValueError, "disconnected"):
            bridge.read(stale, "session.list", {})

    def test_projection_failure_does_not_lose_the_rest_of_a_gateway_batch(self):
        sid = self.call("session.create", project="folder", cwd=str(self.root))["session_id"]
        self.peer.inbound = [
            Event("session.title", sid, {"title": "unavailable"}),
            Event("message.complete", sid, {"text": "Final reply"}),
        ]
        with patch("protocol.session_label", side_effect=ValueError("Bad title")):
            self.conn.poll()
        self.assertEqual([kind for kind, _ in self.events], ["error", "message.complete"])
        self.assertEqual(self.events[-1][1]["text"], "Final reply")

    def test_failed_connection_initialization_drops_the_attached_client(self):
        env = Mock(profile="default")
        env.connect.return_value = (self.conn.env, object(), dict(self.conn.details))
        client = Mock(capabilities={})
        client.start.return_value = Event("gateway.ready", None, {})
        bridge = Bridge(lambda *args: None, environment=lambda: env, client=lambda _: client)
        with patch("bridge.PromptHints.mode", side_effect=OSError("Unavailable")), self.assertRaises(OSError):
            bridge.handle("connect", {})
        client.close.assert_called_once_with()
        self.assertIsNone(bridge.connection)

    def test_workspace_rejects_private_files_and_escapes(self):
        (self.root / ".env").write_text("private")
        (self.root / "main.txt").write_text("hello")
        (self.root / "pointer").symlink_to(self.root / "main.txt")
        for params in ({}, {"project": "none"}, {"cwd": str(self.root)}):
            with self.assertRaises(ValueError):
                self.call("workspace.files", **params)
            with self.assertRaises(ValueError):
                self.call("workspace.preview", path="main.txt", **params)
        self.assertFalse((self.root / "Library").exists())
        choice = {"project": "folder", "cwd": str(self.root)}
        self.assertEqual(self.call("workspace.files", **choice)["files"], [{"path": "main.txt", "size": 5}])
        self.assertEqual(self.call("workspace.preview", path="main.txt", **choice)["text"], "hello")
        for name in ("pointer", ".env", "../outside", str(self.root / "main.txt")):
            with self.assertRaises(ValueError):
                self.call("workspace.preview", path=name, **choice)

    def test_explicit_offline_history_never_connects_or_reads_messenger_rows(self):
        home = self.root / ".hermes"
        home.mkdir()
        db = sqlite3.connect(home / "state.db")
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, source TEXT, created_source TEXT,
                started_at REAL, message_count INTEGER, hidden INTEGER);
            CREATE TABLE messages (id INTEGER PRIMARY KEY, role TEXT, content TEXT, timestamp REAL, session_id TEXT);
        """)
        for index, (source, origin, hidden) in enumerate([
            ("local", "tui", 0), ("local", "telegram", 0), ("discord", "local", 0), ("cli", "cli", 1)
        ]):
            db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?)",
                       (str(index), f"session-{index}", source, origin, index, 1, hidden))
            db.execute("INSERT INTO messages VALUES (?,?,?,?,?)",
                       (index, "user", f"content-{index}", index, str(index)))
        db.commit()
        factory = Mock()
        bridge = Bridge(lambda *args: None, environment=lambda: Environment({"HOME": str(self.root)}), client=factory)
        self.addCleanup(bridge.close)
        self.assertTrue(bridge.handle("offline", {"profile": "default"})["offline"])
        listed = bridge.handle("session.list", {})["sessions"]
        self.assertEqual([row["title"] for row in listed], ["session-0"])
        self.assertFalse(listed[0]["resumable"])
        self.assertEqual((listed[0]["project"], listed[0]["cwd"]), ("", ""))
        db.execute("ALTER TABLE sessions ADD COLUMN cwd TEXT")
        db.execute("UPDATE sessions SET cwd = '/selected'")
        db.commit()
        listed = bridge.handle("session.list", {})["sessions"]
        self.assertEqual([(s["project"], s["cwd"]) for s in listed], [("folder", "/selected")])
        params = {"session_id": listed[0]["id"]}
        self.assertEqual(bridge.handle("session.transcript", params)["history"][0]["content"], "content-0")
        for method in ("session.resume", "session.create", "tasks.command", "prompt.submit", "model.switch"):
            with self.assertRaises(ValueError):
                bridge.handle(method, params)
        with self.assertRaises(ValueError):
            bridge.handle("session.transcript", {"session_id": "0"})
        db.execute("UPDATE sessions SET created_source = 'slack'")
        db.commit()
        with self.assertRaises(ValueError):
            bridge.handle("session.transcript", params)
        factory.assert_not_called()

    def test_handshake_retries_incomplete_owner_response_without_replaying_requests(self):
        env = Mock(profile="default")
        env.connect.return_value = (self.conn.env, object(), dict(self.conn.details))
        client = Mock(capabilities={})
        client.start.side_effect = [
            GatewayUnavailable("not ready", returncode=69),
            GatewayUnavailable("inaccessible", ("omh-attach: gateway inaccessible: incomplete_control_response",), 1),
            Event("gateway.ready", None, {}),
        ]
        handler = Bridge(lambda *args: None, environment=lambda: env, client=lambda _: client)
        with patch("bridge.time.sleep"):
            self.assertEqual(handler.handle("connect", {})["profile"], "default")
        self.assertEqual(client.start.call_count, 3)
        client.call.assert_not_called()
        handler.close()
        client.start.reset_mock()
        client.start.side_effect = GatewayUnavailable("invalid peer", ("access denied",), 1)
        with self.assertRaises(GatewayUnavailable):
            handler.handle("connect", {})
        self.assertEqual(client.start.call_count, 1)

    def test_usage_prefers_canonical_stats_and_falls_back_only_on_unsupported(self):
        sid = self.call("session.create", project="folder", cwd=str(self.root))["session_id"]
        self.peer.returned["session.stats"] = {"total_tokens": 80}
        self.assertEqual(self.call("session.usage", session_id=sid), {"total_tokens": 80})
        self.peer.returned["session.stats"] = GatewayCallError("session.stats", -32601, "unknown")
        self.peer.returned["session.usage"] = {"calls": 2}
        self.assertEqual(self.call("session.usage", session_id=sid), {"calls": 2})
        self.peer.returned["session.stats"] = GatewayCallError("session.stats", 401, "refused")
        with self.assertRaises(GatewayCallError):
            self.call("session.usage", session_id=sid)

    def test_bridge_requires_connection_and_only_scoped_extras(self):
        bridge = Bridge(lambda *args: None)
        with self.assertRaises(ValueError):
            bridge.handle("session.create", {})
        client = protocol.DesktopClient(None)
        frame = {"session_id": "sid", "row_id": 5, "author": "user", "emoji": "👍"}
        with patch.object(client, "_write") as write:
            request = client._send_call("message.react", frame, set())
            write.assert_called_once_with({"jsonrpc": "2.0", "id": request, "method": "message.react", "params": frame})
        for bad in ({"author": "agent"}, {"emoji": "other"}, {"row_id": True}, {"newest_role": "assistant"}):
            with self.assertRaises(ValueError):
                client.call("message.react", {**frame, **bad})
        for method, params in (("session.usage", {}),
                               ("cron.manage", {"action": "remove"}), ("config.set", {"key": "yolo"})):
            with self.assertRaises(ValueError):
                client.call(method, params)

    def test_plugin_changes_can_only_name_a_catalog_entry_or_an_installed_plugin(self):
        client = protocol.DesktopClient(None)
        consent = {"sha": "a" * 40, "hash": "b" * 64}
        install = {"action": "install", "catalog_name": "example", "enable": True, "inspected_sha": "a" * 40}
        with patch.object(client, "_write") as write:
            for params in (
                {"action": "list"}, {"action": "inspect", "catalog_name": "example"},
                install, {**install, "capability_consent": consent},
                {"action": "toggle", "key": "tools/example", "enable": False},
                {"action": "update", "name": "example"}, {"action": "remove", "name": "example"},
                {"action": "update", "name": "example", "accept_capabilities": True},
            ):
                client._send_call("plugins.manage", params, set())
            self.assertEqual(write.call_count, 8)
            write.reset_mock()
            for params in (
                {}, {"action": "install"}, {"action": "install", "enable": True}, {"action": "install_desktop"},
                {**install, "force": True}, {**install, "ref": "main"}, {**install, "profile": "other"},
                {**install, "identifier": "https://example.org/x"}, {**install, "catalog_name": "../x"},
                {**install, "enable": "yes"}, {**install, "capability_consent": True},
                {**install, "capability_consent": {**consent, "all": True}},
                {"action": "update", "name": "example", "accept_capabilities": False},
                {"action": "update", "name": "example", "force": True}, {"action": "update_all"},
                {"action": "remove", "name": ""}, {"action": "remove", "name": "x", "force": True},
                {"action": "toggle", "key": "x"}, {"action": "settings", "key": "x", "values": {}},
            ):
                with self.subTest(params=params), self.assertRaises(ValueError):
                    client._send_call("plugins.manage", params, set())
            write.assert_not_called()

    def test_workspace_preview_blocks_secret_files_private_keys_and_hardlinks(self):
        import os
        choice = {"project": "folder", "cwd": str(self.root)}
        (self.root / "credentials.json").write_text('{"token":"x"}', encoding="utf-8")
        (self.root / "pem.txt").write_text("-----BEGIN RSA PRIVATE KEY-----\nabc\n", encoding="utf-8")
        outside = self.root.parent / "outside-secret.txt"
        outside.write_text("secret", encoding="utf-8")
        self.addCleanup(lambda: outside.unlink(missing_ok=True))
        hardlink = self.root / "linked.txt"
        if os.name == "posix":
            os.link(outside, hardlink)
        for name in ("credentials.json", "pem.txt", *(["linked.txt"] if os.name == "posix" else [])):
            with self.assertRaises(ValueError, msg=name):
                self.call("workspace.preview", path=name, **choice)

    def test_concurrent_pending_and_info_reads_do_not_race_with_mutations(self):
        import threading
        sid = self.call("session.create", project="folder", cwd=str(self.root))["session_id"]
        errors = []

        def mutate():
            try:
                for i in range(100):
                    with self.conn._lock:
                        self.conn.pending[f"r{i}"] = {"session_id": sid, "request_id": f"r{i}"}
                        self.conn.sessions[sid]["info"]["running"] = bool(i % 2)
                        self.conn.pending.pop(f"r{i}", None)
            except Exception as exc:
                errors.append(exc)

        def read_loop():
            try:
                for _ in range(100):
                    self.conn.read("approval.pending", {"session_id": sid})
                    self.conn.read("session.info", {"session_id": sid})
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=mutate), threading.Thread(target=read_loop)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
