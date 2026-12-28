"""Real OMH record admission in disposable homes. No access to personal profiles."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from omh.plugin_bundle.omh import memory_admission as admission
from omh.plugin_bundle.omh import memory_store_io as store
from omh.plugin_bundle.omh.project_identity import mint_explicit_project_identity

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

import memory


class TestDesktopMemory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.project = self.root / "repo"
        self.identity = mint_explicit_project_identity(self.project)
        self.local = self.project / ".omh"
        self.profile = self.root / "profile"
        self.home = self.profile / "omh"
        self.home.mkdir(parents=True)
        self.env = {"HERMES_HOME": str(self.profile), "OMH_HOME": str(self.home)}
        self.folder = {"project": "folder", "cwd": str(self.project)}

    def read(self, params, info=None):
        return memory.memory_request(self.env, "memory.get", params, info or {})

    def capture(self, home, summary, *, approve=True, **scope):
        data = admission.capture_project_memory_candidate(home, summary, force_review=True, **scope)
        candidate = data["candidate"]
        if approve:
            return admission.approve_project_memory_candidate(
                home, candidate["candidate_id"],
                expected_revision=admission.project_memory_review_revision(candidate),
            )["record"]

    def test_approved_graph_real_edges_excludes_candidates_and_other_scopes(self):
        self.capture(self.local, "Hermes uses SQLite.")
        self.capture(self.local, "Private pending note", approve=False)
        self.capture(self.home, "Desktop uses Hermes.", scope_ref=self.identity)
        self.capture(self.home, "Other uses Python.", scope_ref="repo:" + "b" * 32)
        self.capture(self.home, "Personal uses Ruby.", scope_kind="user-global", scope_ref="default")
        before = {p: p.stat().st_mtime_ns for p in self.root.rglob("*")}
        graph = self.read(self.folder)["graph"]
        self.assertEqual((graph["total"], graph["pending"]), (2, 1))
        self.assertEqual(
            {(e["from"], e["relation"], e["to"]) for e in graph["edges"]},
            {("hermes", "uses", "sqlite"), ("desktop", "uses", "hermes")},
        )
        self.assertNotRegex(json.dumps(graph), "pending note|Other|Ruby")
        self.assertEqual(self.read({})["graph"]["records"][0]["summary"], "Personal uses Ruby.")
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.root.rglob("*")})

    def test_live_session_info_owns_project_even_if_renderer_supplies_a_folder(self):
        self.capture(self.local, "Hermes uses SQLite.")
        request = {**self.folder, "session_id": "bound"}
        self.assertFalse(self.read(request, {"project": "none"})["graph"]["records"])
        bound = self.read({"session_id": "bound"}, self.folder)
        self.assertEqual(bound["graph"]["records"][0]["summary"], "Hermes uses SQLite.")

    def test_unidentified_project_never_falls_back_to_personal_memory(self):
        other = self.root / "unidentified"
        other.mkdir()
        self.capture(self.home, "Personal uses Ruby.", scope_kind="user-global", scope_ref="default")
        folder = {"project": "folder", "cwd": str(other)}
        graph = self.read(folder)["graph"]
        self.assertEqual(graph["scope"], "project")
        self.assertIn("issue", graph)
        self.assertFalse(graph["records"])
        selected = self.read({**folder, "scope": "profile"})["graph"]
        self.assertEqual(selected["total"], 1)

    def test_revoked_and_tampered_reviews_are_ineligible(self):
        record = self.capture(self.local, "Hermes uses SQLite.")
        review = store.memory_reviews_dir(self.local) / (record["admission"]["review_id"] + ".json")
        value = json.loads(review.read_text())
        value["payload_digest"] = "unrelated"
        review.write_text(json.dumps(value))
        self.assertFalse(self.read(self.folder)["graph"]["records"])
        review.unlink()
        self.assertFalse(self.read(self.folder)["graph"]["records"])

    def test_hermes_file_usage_only_and_linked_store_refused(self):
        folder = self.profile / "memories"
        folder.mkdir()
        (folder / "MEMORY.md").write_text("Personal note\n§\nOther note")
        (folder / "USER.md").symlink_to(folder / "MEMORY.md")
        (self.local / "memory").symlink_to(self.home)
        snapshot = self.read(self.folder)
        self.assertEqual(snapshot["usage"][0], {"entries": 2, "chars": 26})
        self.assertIsNone(snapshot["usage"][1])
        self.assertNotIn("Personal note", json.dumps(snapshot))
        self.assertIn("issue", snapshot["graph"])

    def test_only_well_typed_preferences_can_reach_hermes(self):
        with patch.object(memory, "_config", return_value={"values": {}}) as save:
            for key, value in (("provider", True), ("write_approval", 1), ("recall_mode", "always")):
                with self.assertRaises(ValueError):
                    memory.memory_request(self.env, "memory.set", {
                        "key": key, "value": value, "revision": "a" * 64,
                    }, {})
            with self.assertRaises(ValueError):
                memory.memory_request(self.env, "memory.set", {"key": "memory_enabled", "value": False}, {})
            save.assert_not_called()
            valid = {"key": "memory_enabled", "value": False, "revision": "a" * 64}
            memory.memory_request(self.env, "memory.set", {**valid, "home": "/wrong"}, {})
            save.assert_called_once_with(self.env, valid)

    def test_read_one_profile_file_only_on_request_and_never_forward_to_hermes(self):
        from bridge import Connection

        folder = self.profile / "memories"
        folder.mkdir()
        (folder / "MEMORY.md").write_bytes("\ufeffFirst\r\n§\r\nSecond".encode())
        (folder / "USER.md").write_text("Different profile notes")
        client = Connection(None, self.env, {}, None)
        with patch.object(memory, "_config", side_effect=AssertionError("no configuration access")):
            data = client.handle("memory.file", {"name": "MEMORY.md"})
            self.assertEqual(data, {
                "state": "ready", "text": "First\n§\nSecond", "usage": {"entries": 2, "chars": 14},
            })
            self.assertEqual(client.handle("memory.file", {"name": "USER.md"})["text"], "Different profile notes")
            for params in ({"name": "../config.yaml"}, {"name": "USER.md", "home": str(self.project)},
                           {"name": "MEMORY.md", "profile": "other"}, {"name": []}, {}, {"name": "user.md"}):
                with self.assertRaises(ValueError):
                    client.handle("memory.file", params)

    def test_without_protected_directory_operations_reading_still_works_but_history_stays_off(self):
        path = Path(self.env["HERMES_HOME"]) / "memories"
        path.mkdir(parents=True, exist_ok=True)
        (path / "USER.md").write_text("Preferences", encoding="utf-8")
        with patch.object(memory.os, "supports_dir_fd", set()):
            result = memory.memory_request(self.env, "memory.file", {"name": "USER.md"}, {})
        self.assertEqual(result["text"], "Preferences")
        self.assertFalse(result["history_available"])

    def test_document_states_and_unlinked_bounded_reads(self):
        folder = self.profile / "memories"
        note = folder / "USER.md"

        def read():
            return memory.memory_request(self.env, "memory.file", {"name": "USER.md"}, {})

        self.assertEqual(read()["state"], "missing")
        self.assertFalse(folder.exists())
        folder.mkdir()
        note.write_text("  \n")
        self.assertEqual(read()["state"], "empty")
        for invalid in (b"\xff", b"bad\0data", b"x" * (memory._MAX_FILE + 1)):
            note.write_bytes(invalid)
            self.assertEqual(read(), {"state": "unavailable", "usage": None})
        note.unlink()
        other = self.project / "USER.md"
        other.write_text("Outside the local profile")
        note.hardlink_to(other)
        self.assertEqual(read()["state"], "unavailable")
        note.unlink()
        note.symlink_to(other)
        self.assertEqual(read()["state"], "unavailable")
        note.unlink()
        folder.rmdir()
        folder.symlink_to(self.project, target_is_directory=True)
        self.assertEqual(read()["state"], "unavailable")
        self.assertNotIn("Outside", json.dumps(self.read({})))

    def test_omh_review_decisions_use_selected_scope_and_bound_candidate(self):
        self.capture(self.local, "Local uses SQLite.", approve=False)
        self.capture(self.home, "Personal uses Ruby.", approve=False, scope_kind="user-global", scope_ref="default")
        self.capture(self.home, "Other uses Python.", approve=False, scope_ref="repo:" + "b" * 32)
        project = {"scope": "project", "session_id": "bound"}

        def call(method, params):
            return memory.memory_request(self.env, "memory." + method, params, self.folder)

        result = call("pending", project)
        self.assertEqual([card["summary"] for card in result["cards"]], ["Local uses SQLite."])
        current = result["cards"][0]
        self.assertTrue(current["canApprove"])
        decision = {**project, "decision": "approve", "id": current["id"],
                    "revision": current["revision"], "confirmed": True}
        for bad in ({"revision": "stale"}, {"confirmed": 1}, {"cwd": "/elsewhere"}, {"decision": "apply"}):
            with self.assertRaises(ValueError):
                call("review", {**decision, **bad})
        self.assertFalse(self.read(self.folder)["graph"]["records"])
        self.assertEqual(call("review", decision), {"decision": "approve"})
        self.assertEqual(self.read(self.folder)["graph"]["records"][0]["summary"], "Local uses SQLite.")
        with self.assertRaises(ValueError):
            call("review", decision)
        personal = call("pending", {"scope": "profile"})["cards"][0]
        self.assertEqual(personal["summary"], "Personal uses Ruby.")
        self.assertEqual(call("review", {
            "scope": "profile", "decision": "reject", "id": personal["id"],
            "revision": personal["revision"], "confirmed": True,
        }), {"decision": "reject"})
        self.assertFalse(call("pending", {"scope": "profile"})["cards"])
        self.assertFalse(self.read({})["graph"]["records"])

    def test_review_refuses_changed_candidate_and_linked_index_lock(self):
        self.capture(self.local, "Use SQLite.", approve=False)
        request = {"scope": "project", **self.folder}
        card = memory.memory_request(self.env, "memory.pending", request, {})["cards"][0]
        proposal = self.local / "memory" / "candidates" / (card["id"] + ".json")
        original = proposal.read_bytes()
        proposal.write_text(json.dumps({**json.loads(original), "summary": "Changed."}))
        params = {**request, "decision": "approve", "confirmed": True, "revision": card["revision"], "id": card["id"]}
        with self.assertRaises(ValueError):
            memory.memory_request(self.env, "memory.review", params, {})
        proposal.write_bytes(original)
        target = self.root / "other"
        target.write_text("untouched")
        lock = self.local / "memory" / ".index.json.lock"
        lock.unlink(missing_ok=True)
        lock.symlink_to(target)
        with self.assertRaises(ValueError):
            memory.memory_request(self.env, "memory.review", params, {})
        self.assertEqual(target.read_text(), "untouched")
        self.assertEqual(proposal.read_bytes(), original)

    def test_review_hermes_queue_exposes_only_local_proposals_with_pinned_entries(self):
        queue = self.profile / "pending" / "memory"
        queue.mkdir(parents=True)
        payload = {"action": "patch", "target": "user", "matched_entry": "Use blue",
                   "old_text": "blue", "content": "pink"}
        private = "Private unrelated metadata"
        for key, edit in [("ba123456", payload), ("ba123457", {**payload, "matched_entry": ""})]:
            record = {"subsystem": "memory", "id": key, "payload": edit, "summary": private}
            (queue / (key + ".json")).write_text(json.dumps(record))
        (queue / "ffff1111.json").symlink_to(queue / "ba123456.json")

        def pending():
            return memory.memory_request(self.env, "memory.pending", {"scope": "hermes"}, {})

        self.assertNotIn("pink", json.dumps(self.read({})))
        result = pending()
        self.assertNotIn(private, json.dumps(result))
        self.assertEqual(result["skipped"], 1)
        card, legacy = result["cards"]
        self.assertEqual(card["edits"], [{"action": "patch", "content": "pink", "match": "blue", "entry": "Use blue"}])
        self.assertTrue(card["canApprove"])
        self.assertFalse(legacy["canApprove"])
        (self.profile / "memories").mkdir()
        (self.profile / "memories" / "USER.md").write_text("Use purple")
        self.assertNotEqual(pending()["cards"][0]["revision"], card["revision"])
        with self.assertRaises(ValueError):
            memory.memory_request(self.env, "memory.review", {
                "scope": "hermes", "decision": "reject", "id": card["id"], "revision": card["revision"],
            }, {})

    def test_history_is_opt_in_private_bounded_and_preserves_bytes(self):
        from bridge import Connection

        client = Connection(None, self.env, {}, None)
        folder = self.profile / "memories"
        folder.mkdir()
        name = "USER.md"
        file = folder / name
        history = self.profile / ".omh-desktop-memory"
        first = "\ufeffFirst\r\n§\r\nSecond".encode()
        file.write_bytes(first)
        client.handle("memory.file", {"name": name})
        self.assertFalse(history.exists())
        result = client.handle("memory.history", {"name": name})
        self.assertNotIn("First", json.dumps(result))
        self.assertTrue(result["versions"][0]["current"])
        self.assertEqual(client.handle("memory.history", {"name": name}), result)
        self.assertEqual(history.stat().st_mode & 0o077, 0)
        self.assertEqual(next(history.iterdir()).stat().st_mode & 0o077, 0)
        version = result["versions"][0]["id"]
        file.write_text("Now")
        selected = {"name": name, "version": version}
        preview = client.handle("memory.compare", selected)
        self.assertEqual(preview["rows"][0], ["replace", "Now", "First\n"])
        with self.assertRaises(ValueError):
            client.handle("memory.compare", {**selected, "name": "MEMORY.md"})
        with self.assertRaises(ValueError):
            client.handle("memory.compare", {**selected, "version": "../../elsewhere"})
        restore = {**selected, "revision": preview["revision"], "confirmed": True}
        with patch("memory_review.run_hermes") as validate:
            with self.assertRaises(ValueError):
                client.handle("memory.restore", {**restore, "confirmed": 1})
            file.write_text("Updated")
            with self.assertRaises(ValueError):
                client.handle("memory.restore", restore)
            validate.assert_not_called()
            file.write_text("Now")
            self.assertEqual(client.handle("memory.restore", restore), {"restored": True})
            validate.assert_called_once_with(self.env, {"action": "validate", "name": name, "text": "First\n§\nSecond"})
        self.assertEqual(file.read_bytes(), first)
        self.assertTrue(any(p.read_bytes() == b"Now" for p in history.iterdir()))
        for i in range(25):
            file.write_text(str(i))
            versions = client.handle("memory.history", {"name": name})["versions"]
        self.assertEqual(len(versions), 20)
        self.assertEqual(len(list(history.iterdir())), 20)

    def test_history_detects_drift_during_validation_and_corrupt_snapshot(self):
        from memory_history import locked

        name = "MEMORY.md"
        folder = self.profile / "memories"
        folder.mkdir()
        file = folder / name
        file.write_text("Saved")
        request = {"name": name}
        saved = memory.memory_request(self.env, "memory.history", request, {})["versions"][0]
        request["version"] = saved["id"]
        file.unlink()
        preview = memory.memory_request(self.env, "memory.compare", request, {})
        self.assertTrue(preview["missing"])
        with patch("memory_review.run_hermes", side_effect=lambda *_: file.write_text("Changed during validation")):
            with self.assertRaises(ValueError):
                memory.memory_request(self.env, "memory.restore",
                                      {**request, "revision": preview["revision"], "confirmed": True}, {})
        self.assertEqual(file.read_text(), "Changed during validation")
        with locked(self.profile, name):
            with self.assertRaises(ValueError):
                memory.memory_request(self.env, "memory.compare", request, {})
        snap = next((self.profile / ".omh-desktop-memory").iterdir())
        snap.write_text("Tampered")
        with self.assertRaises(ValueError):
            memory.memory_request(self.env, "memory.compare", request, {})
        snap.unlink()
        snap.symlink_to(file)
        with self.assertRaises(ValueError):
            memory.memory_request(self.env, "memory.compare", request, {})

    def test_history_never_traverses_a_linked_file_lock_or_snapshot_directory(self):
        folder = self.profile / "memories"
        folder.mkdir()
        name = "USER.md"
        outside = self.root / "unrelated"
        outside.write_text("Sensitive")

        def refused():
            with self.assertRaises(ValueError):
                memory.memory_request(self.env, "memory.history", {"name": name}, {})

        lock = folder / (name + ".lock")
        lock.symlink_to(outside)
        refused()
        lock.unlink()
        (folder / name).hardlink_to(outside)
        refused()
        (folder / name).unlink()
        (folder / name).write_text("Memory")
        (self.profile / ".omh-desktop-memory").symlink_to(self.project, target_is_directory=True)
        refused()
        self.assertEqual(outside.read_text(), "Sensitive")
        self.assertFalse(list(self.project.glob("USER.md.*")))
