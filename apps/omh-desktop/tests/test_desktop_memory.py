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
