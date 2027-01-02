"""Tests for Phase 1 desktop workbench adapter RPCs: search, subagents, rename, delete, rewind."""

from __future__ import annotations

from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unicodedata
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

from bridge import Connection
from offline import LocalHistory
import search
from test_bridge import Peer


def _seed_state_db(home: Path) -> None:
    db = sqlite3.connect(home / "state.db")
    try:
        db.executescript(
            """
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY,
                title TEXT,
                source TEXT,
                created_source TEXT,
                started_at REAL,
                last_activity_at REAL,
                message_count INTEGER,
                hidden INTEGER,
                cwd TEXT
            );
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT,
                role TEXT,
                content TEXT,
                display_kind TEXT,
                _compressed_summary INTEGER,
                active INTEGER
            );
            """
        )
        sessions = [
            ("local-1", "Deploy checklist", "tui", "tui", 100.0, 200.0, 2, 0, str(home)),
            ("local-2", "Wildcard 100% test", "desktop", "desktop", 90.0, 150.0, 2, 0, str(home)),
            ("hidden-1", "Secret note", "tui", "tui", 80.0, 180.0, 1, 1, str(home)),
            ("tg-1", "Telegram deploy", "telegram", "telegram", 70.0, 190.0, 1, 0, str(home)),
        ]
        db.executemany("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", sessions)
        messages = [
            ("local-1", "user", "Check 배포 pipeline\n\n<omh-context>\n[System note: automated OMH context, NOT the person's words; their message outranks it.]\nINTERNAL_SECRET_ONLY\n</omh-context>", None, 0, 1),
            ("local-1", "assistant", json.dumps([
                {"type": "thinking", "text": "PRIVATE_REASONING_TOKEN"},
                {"type": "text", "text": "All release checks passed cleanly."},
            ]), None, 0, 1),
            ("local-1", "assistant", "HIDDEN_SUMMARY_TOKEN", "hidden", 0, 1),
            ("local-1", "assistant", "COMPRESSED_ONLY_TOKEN", None, 1, 1),
            ("local-2", "user", "Looking for literal 100%_match path", None, 0, 1),
            ("hidden-1", "user", "Check release checks in hidden chat", None, 0, 1),
            ("tg-1", "user", "Check release checks in telegram", None, 0, 1),
        ]
        db.executemany(
            "INSERT INTO messages (session_id, role, content, display_kind, _compressed_summary, active) VALUES (?, ?, ?, ?, ?, ?)",
            messages,
        )
        db.commit()
    finally:
        db.close()


class TestWorkbenchAdapter(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        _seed_state_db(self.root)
        self.env = {"HOME": str(self.root), "HERMES_HOME": str(self.root), "OMH_HOME": str(self.root / "omh")}
        self.events = []
        self.peer = Peer()
        self.conn = Connection(
            self.peer,
            self.env,
            {"profile": "default"},
            lambda *args: self.events.append(args),
        )
        self.addCleanup(self.conn.close)

    def test_session_search_filters_local_visible_messages_and_scrubs_internal_text(self):
        hits = self.conn.read("session.search", {"query": "release checks"})
        self.assertEqual([row["session_id"] for row in hits["results"]], ["local-1"])
        self.assertIn("release checks", hits["results"][0]["snippet"])

        # Non-ASCII single-word / short query works
        ko = self.conn.read("session.search", {"query": "배포"})
        self.assertEqual([row["session_id"] for row in ko["results"]], ["local-1"])

        # SQL LIKE wildcards are escaped literally
        wild = self.conn.read("session.search", {"query": "100%_match"})
        self.assertEqual([row["session_id"] for row in wild["results"]], ["local-2"])

        # Private reasoning, hidden rows, compressed summaries, and omh-context never match
        for forbidden in (
            "PRIVATE_REASONING_TOKEN",
            "HIDDEN_SUMMARY_TOKEN",
            "COMPRESSED_ONLY_TOKEN",
            "INTERNAL_SECRET_ONLY",
            "Secret note",
            "Telegram deploy",
        ):
            res = self.conn.read("session.search", {"query": forbidden})
            self.assertEqual(res["results"], [], f"should not match {forbidden}")

    def test_session_search_matches_composed_and_decomposed_hangul(self):
        composed, decomposed = (unicodedata.normalize(form, "결제 모듈") for form in ("NFC", "NFD"))
        # One word in each form, and a syllable whose final consonant alone is separate.
        mixed = composed[:3] + unicodedata.normalize("NFD", composed[3:])
        partial = composed[:4] + "\ub4c0" + "\u11af"
        self.assertEqual({unicodedata.normalize("NFC", form) for form in (decomposed, mixed, partial)}, {composed})
        forms = {"nfc": composed, "nfd": decomposed, "mixed": mixed, "partial": partial}
        with closing(sqlite3.connect(self.root / "state.db")) as db, db:
            db.execute("INSERT INTO messages (session_id, role, content, _compressed_summary, active) "
                       "VALUES ('local-2', 'user', CAST(x'ff' AS TEXT), 0, 1)")
            for sid, title, body in [("title-" + key, form, "one") for key, form in forms.items()] + [
                    ("body-" + key, "Notes", form + " done") for key, form in forms.items()]:
                db.execute("INSERT INTO sessions VALUES (?, ?, 'tui', 'tui', 1.0, 2.0, 1, 0, ?)", (sid, title, str(self.root)))
                db.execute("INSERT INTO messages (session_id, role, content, _compressed_summary, active) VALUES (?, 'user', ?, 0, 1)", (sid, body))
        for query in forms.values():
            rows = {row["session_id"]: row for row in self.conn.read("session.search", {"query": query})["results"]}
            self.assertEqual(set(rows), {place + key for place in ("title-", "body-") for key in forms})
            for key, form in forms.items():
                self.assertEqual(rows["title-" + key]["title"], form)
        self.assertEqual(self.conn.read("session.search", {"query": "결재 모듈"})["results"], [])

    def test_text_that_cannot_be_decomposed_runs_one_plain_like_per_table(self):
        for query, found in (("release checks", 1), ("发布检查", 0)):
            with self.subTest(query=query):
                self.check_plain_like(query, found)

    def check_plain_like(self, query, found):
        statements = []
        store = search.stores._store

        @contextmanager
        def traced(*args, **kwargs):
            with store(*args, **kwargs) as (db, identity):
                db.set_trace_callback(statements.append)
                yield db, identity

        with patch.object(search.stores, "_store", traced):
            self.assertEqual(len(self.conn.read("session.search", {"query": query})["results"]), found)
        searches = [sql for sql in statements if " LIKE " in sql]
        self.assertEqual([sql.count(" LIKE ") for sql in searches], [1, 1])
        self.assertNotIn("omh_composed", "".join(searches))

    def test_offline_search_returns_opaque_handles(self):
        env_stub = type("Env", (), {
            "env": self.env,
            "profiles": {"default": {"home": str(self.root), "model": "m", "provider": "p", "omh": True}},
        })()
        history = LocalHistory(env_stub, "default")
        self.addCleanup(history.close)
        hits = history.read("session.search", {"query": "release checks"})
        self.assertEqual(len(hits["results"]), 1)
        handle = hits["results"][0]["session_id"]
        self.assertTrue(handle.startswith("history-"))
        self.assertNotEqual(handle, "local-1")

    def test_subagent_steer_and_confirmed_interrupt(self):
        created = self.conn.handle("session.create", {"project": "folder", "cwd": str(self.root)})
        sid = created["session_id"]

        self.conn.handle("subagent.steer", {"session_id": sid, "subagent_id": "sub-1", "text": "Focus on tests"})
        self.assertEqual(
            self.peer.calls[-1],
            ("subagent.steer", {"session_id": sid, "subagent_id": "sub-1", "text": "Focus on tests"}),
        )

        with self.assertRaisesRegex(ValueError, "Confirm"):
            self.conn.handle("subagent.interrupt", {"session_id": sid, "subagent_id": "sub-1"})
        self.conn.handle("subagent.interrupt", {"session_id": sid, "subagent_id": "sub-1", "confirmed": True})
        self.assertEqual(
            self.peer.calls[-1],
            ("subagent.interrupt", {"session_id": sid, "subagent_id": "sub-1"}),
        )

    def test_session_title_and_confirmed_delete(self):
        self.conn.read("session.list", {})
        renamed = self.conn.handle("session.title", {"session_id": "allowed", "title": "Renamed thread"})
        self.assertEqual(renamed["title"], "Renamed thread")
        self.assertEqual(self.peer.calls[-1], ("session.title", {"session_id": "allowed", "title": "Renamed thread"}))

        with self.assertRaisesRegex(ValueError, "Select a conversation"):
            self.conn.handle("session.title", {"session_id": "unknown-id", "title": "Nope"})

        # "allowed" has status "waiting" in Peer.session.active_list, so delete refuses
        with self.assertRaisesRegex(ValueError, "Finish active work"):
            self.conn.handle("session.delete", {"session_id": "allowed", "confirmed": True})

        # An idle live session requires confirmation, closes cleanly, and deletes by stored_id
        created = self.conn.handle("session.create", {"project": "folder", "cwd": str(self.root)})
        sid = created["session_id"]
        stored = created["stored_id"]
        with self.assertRaisesRegex(ValueError, "Confirm deleting"):
            self.conn.handle("session.delete", {"session_id": stored})
        deleted = self.conn.handle("session.delete", {"session_id": stored, "confirmed": True})
        self.assertEqual(deleted, {"deleted": True, "session_id": stored})
        self.assertIn(("session.close", {"session_id": sid}), self.peer.calls)
        self.assertEqual(self.peer.calls[-1], ("session.delete", {"session_id": stored}))
        self.assertNotIn(sid, self.conn.sessions)

    def test_prompt_rewind_requires_confirmation_idle_state_and_valid_row_id(self):
        created = self.conn.handle("session.create", {"project": "folder", "cwd": str(self.root)})
        sid = created["session_id"]

        with self.assertRaisesRegex(ValueError, "Confirm rewinding"):
            self.conn.handle("prompt.submit", {"session_id": sid, "text": "edited", "truncate_before_row_id": 42})

        self.conn.sessions[sid]["info"]["running"] = True
        with self.assertRaisesRegex(ValueError, "Wait for the active turn"):
            self.conn.handle("prompt.submit", {
                "session_id": sid, "text": "edited", "truncate_before_row_id": 42, "confirmed": True,
            })
        self.conn.sessions[sid]["info"]["running"] = False

        with self.assertRaisesRegex(ValueError, "Cannot rewind"):
            self.conn.handle("prompt.submit", {
                "session_id": sid, "text": "edited", "queued": True,
                "truncate_before_row_id": 42, "confirmed": True,
            })

        self.conn.handle("prompt.submit", {
            "session_id": sid, "text": "edited prompt", "truncate_before_row_id": 42, "confirmed": True,
        })
        self.assertEqual(
            self.peer.calls[-1],
            ("prompt.submit", {
                "session_id": sid,
                "text": "edited prompt",
                "truncate_before_row_id": 42,
                "confirm_truncate": True,
            }),
        )

    def test_provider_usage_parses_numeric_unix_timestamps_and_memory_history_skips_corrupted_old_snapshots(self):
        import memory_history
        import provider_usage

        self.assertEqual(provider_usage._time(1_800_000_000), 1_800_000_000)
        self.assertEqual(provider_usage._time(1_800_000_000_000), 1_800_000_000)
        self.assertIsNone(provider_usage._time(-10))
        self.assertIsNone(provider_usage._time(float("nan")))

        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            history_dir = home / ".omh-desktop-memory"
            history_dir.mkdir(mode=0o700)
            # Create 22 snapshots where the oldest one is corrupted with NUL bytes;
            # preserving a new snapshot must prune cleanly without raising.
            base_ns = 1_700_000_000_000_000_000
            for i in range(22):
                payload = f"entry-{i}".encode("utf-8")
                checksum = memory_history.digest(payload)
                snap = history_dir / f"MEMORY.md.{base_ns + i:019d}-{checksum}"
                snap.write_bytes(b"\x00corrupt" if i == 0 else payload)
            with memory_history.directory(home, ".omh-desktop-memory") as folder:
                kept = memory_history._save(folder, "MEMORY.md", b"fresh-entry")
            self.assertEqual(len(kept), memory_history._KEEP)
            self.assertTrue(kept[0].endswith(memory_history.digest(b"fresh-entry")))

    def test_workspace_grep_and_rules_respect_visibility_and_secret_boundaries(self):
        (self.root / "AGENTS.md").write_text("# Repo Rules\nAlways test.\n", encoding="utf-8")
        (self.root / "src").mkdir(exist_ok=True)
        (self.root / "src" / "main.py").write_text("def handle_workbench():\n    return 'ok'\n", encoding="utf-8")
        (self.root / "build").mkdir(exist_ok=True)
        (self.root / "build" / "generated.py").write_text("def handle_workbench():\n    return 'skip'\n", encoding="utf-8")
        (self.root / "secrets.json").write_text('{"token": "handle_workbench"}', encoding="utf-8")
        (self.root / ".env").write_text("SECRET=handle_workbench\n", encoding="utf-8")

        created = self.conn.handle("session.create", {"project": "folder", "cwd": str(self.root)})
        sid = created["session_id"]

        grepped = self.conn.read("workspace.grep", {"session_id": sid, "query": "handle_workbench"})
        paths = [m["path"] for m in grepped["matches"]]
        self.assertEqual(paths, ["src/main.py"])
        self.assertEqual(grepped["matches"][0]["line"], 1)

        rules = self.conn.read("workspace.rules", {"session_id": sid})
        doc_names = [(d["scope"], d["name"]) for d in rules["docs"]]
        self.assertIn(("project", "AGENTS.md"), doc_names)
        self.assertNotIn(("project", "secrets.json"), doc_names)


if __name__ == "__main__":
    unittest.main()
