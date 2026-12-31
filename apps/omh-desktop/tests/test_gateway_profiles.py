"""Desktop gateway monitor with disposable Hermes homes and a live local WAL."""

from __future__ import annotations

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

from fixture_paths import HOME_NAME, symlink_or_skip
import gateway_profiles as gp


class TestGatewayProfiles(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve() / HOME_NAME
        self.work = self.root / "profiles" / "work"
        self.work.mkdir(parents=True)
        self.profiles = {
            "default": {"home": str(self.root), "model": "model-a", "provider": "local", "omh": True},
            "work": {"home": str(self.work), "model": "model-b", "provider": "remote", "omh": False},
        }
        self.reader = gp.GatewayProfiles(self.profiles)

    def gateway(self, home, **overrides):
        connected = {"writer_pid": 319, "writer_start_time": 1234, "state": "connected",
                     "error_message": "private"}
        record = {
            "pid": 319, "start_time": 1234, "hermes_home": str(home), "kind": "hermes-gateway",
            "gateway_state": "running", "active_agents": 2, "restart_requested": True,
            "served_profiles": ["default", "work"], "code_version": "1.1.2", "argv": ["private"],
            "platforms": {
                "slack": connected, "work:discord": connected,
                "telegram": {**connected, "writer_start_time": 1233},
                "work:signal": {**connected, "writer_pid": 112},
            },
            **overrides,
        }
        (home / "gateway_state.json").write_text(json.dumps(record))

    def bots(self, epoch=101.0):
        with patch.object(gp.board, "process_is_record", side_effect=lambda p, t: p == 319 and t == 1234), \
             patch.object(gp.board, "started_at", return_value=epoch), \
             patch.object(gp.board, "resident_bytes", return_value=None):
            return self.reader.snapshot()["bots"]

    def test_live_owner_and_served_platforms_require_matching_writer_stamp(self):
        self.gateway(self.root)
        (self.work / "profile.yaml").write_text("display_name: Work Bot\nother: private\n")
        (self.work / "SOUL.md").write_text("private")
        host, served = self.bots()
        self.assertEqual((host["state"], host["pid"], host["started"]), ("online", 319, 101.0))
        self.assertEqual((served["state"], served["host"], served["pid"]), ("shared", "default", 319))
        self.assertEqual((host["agents"], served["agents"]), (2, 0))
        self.assertEqual(host["platforms"], [{"name": "slack", "state": "connected"}])
        self.assertEqual(served["platforms"], [{"name": "discord", "state": "connected"}])
        self.assertEqual((served["version"], served["running"], served["omh"]), ("1.1.2", True, False))
        self.assertEqual((served["display"], served["model"], served["files"]), ("Work Bot", "model-b", ["SOUL.md"]))
        self.assertNotIn("private", json.dumps([host, served]))
        self.assertNotIn(str(self.root), json.dumps([host, served]))

    def test_stale_or_foreign_records_cannot_claim_a_profile(self):
        for overrides in ({"start_time": 1000}, {"pid": 300}, {"gateway_state": "stopped"},
                          {"hermes_home": str(self.work)}, {"kind": "unrelated"}):
            with self.subTest(overrides=overrides):
                self.gateway(self.root, **overrides)
                host, served = self.bots()
                self.assertIn(host["state"], ("offline", "unknown"))
                self.assertEqual(served["state"], "unknown")
                for bot in (host, served):
                    self.assertEqual((bot["host"], bot["pid"], bot["platforms"], bot["running"]), ("", None, [], False))
        self.gateway(self.root, served_profiles=[])
        self.assertEqual(self.bots()[1]["state"], "unknown")
        self.gateway(self.work, served_profiles=[])
        self.assertEqual(self.bots()[1]["host"], "work")

    def test_poll_clock_jitter_keeps_revision_stable_without_hiding_process_replacement(self):
        self.gateway(self.root)
        before = self.bots()
        self.assertEqual(before, self.bots(101.0002))
        self.assertNotEqual(before, self.bots(102.0))

    def test_named_host_and_broken_standalone_record(self):
        self.gateway(self.work, served_profiles=["default"])
        (self.root / "gateway_state.json").write_bytes(b"{broken")
        first, second = self.bots()
        self.assertEqual((first["state"], first["host"], second["state"]), ("shared", "work", "online"))

    def test_document_reads_allowed_file_only_and_truncates_at_unicode_boundary(self):
        (self.work / "memories").mkdir()
        (self.work / "memories/USER.md").write_bytes(b"\xef\xbb\xbfline\r\n")
        (self.work / "SOUL.md").write_text("a" * (gp._DOCUMENT_BYTES - 1) + "안녕", encoding="utf-8")
        (self.work / "memories/MEMORY.md").write_bytes(b"\x00binary")
        (self.work / "AGENTS.md").write_text("notes")
        self.assertEqual(self.reader.document("work", "USER.md"), {"text": "line\n", "truncated": False})
        soul = self.reader.document("work", "SOUL.md")
        self.assertTrue(soul["truncated"])
        self.assertEqual(soul["text"], "a" * (gp._DOCUMENT_BYTES - 1))
        self.assertEqual(self.reader.document("work", "AGENTS.md")["text"], "notes")
        for profile, name in (("work", "MEMORY.md"), ("work", "../USER.md"), ("work", "config.yaml"),
                              ("work", "memories/USER.md"), ("work", []), ("bad", "USER.md"), ("default", "USER.md")):
            with self.assertRaises(ValueError):
                self.reader.document(profile, name)

    def test_hard_linked_files_are_refused(self):
        target = self.root / "USER.md"
        target.write_text("private")
        os.link(target, self.work / "AGENTS.md")
        self.assertEqual(self.bots()[1]["files"], [])
        with self.assertRaises(ValueError):
            self.reader.document("work", "AGENTS.md")

    def test_linked_folders_and_swapped_files_are_refused(self):
        target = self.root / "USER.md"
        target.write_text("private")
        symlink_or_skip(self.work / "memories", self.root, target_is_directory=True)
        (self.work / "SOUL.md").symlink_to(target)
        self.assertEqual(self.bots()[1]["files"], [])
        for name in ("USER.md", "SOUL.md"):
            with self.assertRaises(ValueError):
                self.reader.document("work", name)
        self.work.rename(self.work.with_name("backup"))
        self.work.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.reader.document("work", "SOUL.md")

    def database(self, home):
        db = sqlite3.connect(home / "state.db")
        db.executescript("""
            PRAGMA journal_mode = WAL;
            CREATE TABLE sessions (id TEXT, input_tokens INTEGER);
            INSERT INTO sessions VALUES ('same', 10000);
            CREATE TABLE session_model_usage (
              model TEXT, billing_provider TEXT, api_call_count INTEGER, input_tokens INTEGER,
              output_tokens INTEGER, cache_read_tokens INTEGER, cache_write_tokens INTEGER,
              reasoning_tokens INTEGER, actual_cost_usd REAL, estimated_cost_usd REAL,
              cost_status TEXT, first_seen REAL, last_seen REAL, task TEXT, billing_base_url TEXT
            );
            INSERT INTO session_model_usage VALUES
              ('m','p',1,10,5,6,7,8,0.2,0,'actual',10,11,'','private'),
              ('m','p',2,20,4,3,1,4,0,0.1,NULL,8,20,'vision','private'),
              ('m','q',1,8,2,0,0,0,0,0,'unknown',10,12,'','private'),
              ('other','p',1,1,2,0,0,0,0,0,'estimated',3,4,'','private');
        """)
        return db

    def test_usage_groups_by_profile_and_route_without_recounting_sessions_or_unknown_prices(self):
        self.database(self.root).close()
        self.database(self.work).close()
        self.profiles["alias"] = self.profiles["default"]
        before = set(self.root.rglob("*"))
        result = self.reader.usage()
        self.assertEqual(set(self.root.rglob("*")), before)
        self.assertEqual((result["issues"], len(result["rows"])), (0, 6))
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(result["rows"][0], {
            "profile": "default", "model": "m", "provider": "p", "calls": 3, "input": 30, "output": 9,
            "cacheRead": 9, "cacheWrite": 8, "reasoning": 12, "actual": 0.2, "estimated": 0.1,
            "first": 8, "last": 20,
        })
        by_route = {(r["provider"], r["model"]): r for r in result["rows"]}
        self.assertIsNone(by_route["q", "m"]["actual"])
        self.assertIsNone(by_route["q", "m"]["estimated"])
        self.assertEqual(by_route["p", "other"]["estimated"], 0)

    def test_usage_cache_tracks_live_wal_and_missing_or_unreadable_stores(self):
        with closing(self.database(self.root)) as writer, patch.object(gp, "_usage_rows", wraps=gp._usage_rows) as read:
            first = self.reader.usage()
            self.assertEqual(first["issues"], 0)
            self.assertEqual(self.reader.usage(), first)
            self.assertEqual(read.call_count, 1)
            writer.execute("UPDATE session_model_usage SET api_call_count=5 WHERE task='vision'")
            writer.commit()
            self.assertEqual(self.reader.usage()["rows"][0]["calls"], 6)
            self.assertEqual(read.call_count, 2)
        (self.work / "state.db").write_bytes(b"not a database")
        self.assertEqual(self.reader.usage()["issues"], 1)

    def test_usage_refuses_a_linked_wal(self):
        self.database(self.root).close()
        self.assertEqual(self.reader.usage()["issues"], 0)
        (self.work / "state.db").write_bytes(b"not a database")
        symlink_or_skip(self.root / "state.db-wal", self.work / "state.db")
        self.assertEqual(self.reader.usage(), {"rows": [], "issues": 2})

    def test_legacy_usage_without_actual_cost_or_status(self):
        with closing(self.database(self.root)) as writer:
            writer.executescript("""
                ALTER TABLE session_model_usage DROP COLUMN cost_status;
                ALTER TABLE session_model_usage DROP COLUMN actual_cost_usd;
            """)
        row = self.reader.usage()["rows"][0]
        self.assertIsNone(row["actual"])
        self.assertEqual(row["estimated"], 0.1)
