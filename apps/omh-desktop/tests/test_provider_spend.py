"""Recorded usage only, from disposable profile stores."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

from fixture_paths import HOME_NAME, symlink_or_skip
import provider_spend as spend


_SCHEMA = """
    CREATE TABLE sessions (
        id TEXT PRIMARY KEY, profile_name TEXT, billing_provider TEXT, model TEXT,
        api_call_count INTEGER, actual_cost_usd REAL, estimated_cost_usd REAL,
        title TEXT DEFAULT 'private-title', system_prompt TEXT DEFAULT 'private-prompt'
    );
    CREATE TABLE session_model_usage (
        session_id TEXT, billing_provider TEXT, model TEXT, task TEXT DEFAULT '',
        billing_mode TEXT DEFAULT '', cost_status TEXT,
        actual_cost_usd REAL DEFAULT 0, estimated_cost_usd REAL DEFAULT 0,
        api_call_count INTEGER DEFAULT 1, input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0,
        billing_base_url TEXT DEFAULT 'https://private.invalid?token=secret',
        PRIMARY KEY (session_id, model, billing_provider, billing_base_url, billing_mode, task)
    );
"""


class ProviderSpendTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name).resolve() / HOME_NAME
        self.home.mkdir()
        self.path = self.home / "state.db"
        self.addCleanup(spend._snapshot.cache_clear)

    def database(self, sql, schema=_SCHEMA):
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript(schema + sql)

    def test_counts_each_main_loop_once_and_keeps_model_switches_and_auxiliary_tasks(self):
        self.database("""
            INSERT INTO sessions (id, billing_provider, model, api_call_count, actual_cost_usd, estimated_cost_usd)
            VALUES ('private-id', 'first', 'a', 8, 1.5, 2), ('old', 'first', 'a', 1, NULL, .2),
                   ('aux-only', 'first', 'c', 2, .4, NULL), ('draft', 'unused', 'd', 0, NULL, 0);
            INSERT INTO session_model_usage VALUES
              ('private-id','first','a','','api_key','actual',1.5,1.6,3,10,5,'private-route'),
              ('private-id','first','a','title_generation','api_key',NULL,0,.1,1,2,1,'private-route'),
              ('private-id','first','b','','api_key','estimated',0,.4,3,20,8,'private-route'),
              ('private-id','second','a','','subscription_included','included',0,0,2,10,7,'private-route'),
              ('aux-only','second','b','vision','',NULL,0,.15,1,10,2,'private-route');
        """)
        result = spend.provider_spend(self.home)
        self.assertFalse(result["truncated"] or result["unavailable"] or result["stale"])
        self.assertGreater(result["as_of"], 0)
        first, second = result["providers"]
        self.assertEqual((first["provider"], first["sessions"], first["calls"]), ("first", 3, 10))
        self.assertAlmostEqual(first["actual_usd"], 1.9)
        self.assertAlmostEqual(first["estimated_usd"], .7)
        self.assertEqual((first["input_tokens"], first["output_tokens"]), (32, 14))
        a, b, c = first["models"]
        self.assertEqual((a["model"], a["calls"], a["sessions"]), ("a", 5, 2))
        self.assertEqual(a["actual_usd"], 1.5)
        self.assertAlmostEqual(a["estimated_usd"], .3)
        self.assertEqual((b["billing_mode"], b["estimated_usd"], c["actual_usd"]), ("api_key", .4, .4))
        self.assertEqual((second["sessions"], second["billing_mode"], second["included"]), (2, "mixed", 1))
        self.assertEqual(second["models"][0]["billing_mode"], "subscription")
        self.assertEqual(second["estimated_usd"], .15)
        self.assertIsNone(second["actual_usd"])
        self.assertNotIn("private", json.dumps(result))

    def test_explicit_zero_unknown_and_included_costs_are_distinct(self):
        self.database("""
            INSERT INTO sessions (id) VALUES ('s');
            INSERT INTO session_model_usage
                (session_id, billing_provider, model, billing_mode, cost_status, api_call_count) VALUES
                ('s','p','unpriced','official_models_api','unknown',7),
                ('s','p','free','official_docs_snapshot','estimated',2),
                ('s','p','zero','','actual',1),
                ('s','q','bundle','subscription_included','included',2);
        """)
        p, q = spend.provider_spend(self.home)["providers"]
        self.assertEqual((p["sessions"], p["calls"], p["billing_mode"]), (1, 10, "unknown"))
        self.assertEqual((p["unpriced"], p["actual_usd"], p["estimated_usd"]), (1, 0, 0))
        unknown, free, zero = p["models"]
        self.assertIsNone(unknown["actual_usd"])
        self.assertIsNone(unknown["estimated_usd"])
        self.assertIsNone(free["actual_usd"])
        self.assertIsNone(zero["estimated_usd"])
        self.assertEqual((q["included"], q["unpriced"], q["billing_mode"]), (1, 0, "subscription"))
        self.assertIsNone(q["actual_usd"])
        self.assertIsNone(q["estimated_usd"])

    def test_voice_turns_already_count_in_the_session_summary(self):
        self.database("""
            INSERT INTO sessions (id, billing_provider, model, api_call_count, estimated_cost_usd)
                VALUES ('s','original','standard',2,.6);
            INSERT INTO session_model_usage (session_id, billing_provider, model, task, api_call_count, estimated_cost_usd)
                VALUES ('s','voice','speech','voice_chat',2,.6);
        """)
        p, = spend.provider_spend(self.home)["providers"]
        self.assertEqual((p["provider"], p["calls"], p["estimated_usd"]), ("voice", 2, .6))

    def test_named_profile_does_not_scan_neighbors_or_read_prompts_auth_and_route_details(self):
        self.database("""
            INSERT INTO sessions (id, profile_name, api_call_count) VALUES
                ('a','work',1), ('b','default',1), ('c',NULL,1);
            INSERT INTO session_model_usage (session_id, billing_provider, model, estimated_cost_usd) VALUES
                ('a','p','model',.5), ('b','foreign','model',100), ('c','p','legacy',.25);
        """)
        named = self.home / "profiles" / "work"
        named.mkdir(parents=True)
        self.path.rename(named / "state.db")
        self.path.write_bytes(b"neighbor")
        read = set()
        with spend.stores._store(named) as (db, _):
            def authorize(action, table, column, *_):
                if action == sqlite3.SQLITE_READ:
                    read.add((table, column))
                return sqlite3.SQLITE_OK
            db.set_authorizer(authorize)
            rows = list(spend._rows(db, "work"))
            self.assertTrue(all(isinstance(row[0], int) for row in rows))
        self.assertFalse({"title", "system_prompt", "billing_base_url"} & {column for _, column in read})
        p, = spend.provider_spend(named)["providers"]
        self.assertEqual((p["provider"], p["sessions"], p["estimated_usd"]), ("p", 2, .75))
        self.assertTrue(spend.provider_spend(self.home)["unavailable"])

    def test_legacy_stores_and_idle_wal_are_read_without_creating_files(self):
        self.assertTrue(spend.provider_spend(self.home)["unavailable"])
        self.assertFalse(self.path.exists())
        self.database("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE sessions (id TEXT PRIMARY KEY, model TEXT, input_tokens INTEGER, estimated_cost_usd REAL);
            INSERT INTO sessions VALUES ('s','local',12,.25);
        """, schema="")
        before = self.path.read_bytes(), set(self.home.iterdir())
        p, = spend.provider_spend(str(self.home))["providers"]
        self.assertEqual((p["provider"], p["estimated_usd"], p["input_tokens"]), ("unknown", .25, 12))
        self.assertEqual(before, (self.path.read_bytes(), set(self.home.iterdir())))
        self.database("""
            CREATE TABLE session_model_usage (session_id TEXT, model TEXT, billing_provider TEXT, estimated_cost_usd REAL);
            INSERT INTO session_model_usage VALUES ('s','legacy','route',.5);
        """, schema="")
        p, = spend.provider_spend(self.home)["providers"]
        self.assertEqual((p["provider"], p["estimated_usd"]), ("route", .5))

    def test_cache_reuses_unchanged_snapshot_but_live_wal_and_caller_edits_are_isolated(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("PRAGMA journal_mode=WAL;" + _SCHEMA + """
                INSERT INTO sessions (id) VALUES ('s');
                INSERT INTO session_model_usage (session_id, billing_provider, model, estimated_cost_usd)
                  VALUES ('s','route','model',.75);
            """)
            with patch.object(spend, "_rows", wraps=spend._rows) as read, patch.object(spend, "time") as clock:
                clock.time.return_value = 1234
                clock.monotonic.return_value = 10
                spend.provider_spend(self.home)["providers"].clear()
                self.assertEqual(spend.provider_spend(self.home)["providers"][0]["estimated_usd"], .75)
                self.assertEqual(read.call_count, 1)
                db.execute("UPDATE session_model_usage SET estimated_cost_usd=1.25")
                db.commit()
                self.assertEqual(spend.provider_spend(self.home)["providers"][0]["estimated_usd"], 1.25)
                self.assertEqual(read.call_count, 2)
                clock.monotonic.return_value += 15
                spend.provider_spend(self.home)
                self.assertEqual(read.call_count, 3)

    def test_limits_and_invalid_amounts_cannot_be_mistaken_for_complete_spend(self):
        self.database("""
            INSERT INTO sessions (id) VALUES ('s');
            INSERT INTO session_model_usage (session_id, billing_provider, model, estimated_cost_usd) VALUES
                ('s','p','a',.5), ('s','p','b',.5), ('s','p','c',1e999),
                ('s','https://private.invalid','sk-private',-42);
        """)
        with patch.object(spend, "_MODEL_LIMIT", 1):
            result = spend.provider_spend(self.home)
        self.assertTrue(result["truncated"])
        p, hidden = result["providers"]
        self.assertEqual((p["sessions"], p["calls"], p["estimated_usd"], p["unpriced"]), (1, 3, 1, 1))
        self.assertEqual((hidden["provider"], hidden["unpriced"]), ("unknown", 1))
        self.assertNotIn("private", json.dumps(result, allow_nan=False))
        spend._snapshot.cache_clear()
        with patch.object(spend, "_ROW_LIMIT", 2):
            result = spend.provider_spend(self.home)
        self.assertTrue(result["truncated"])
        self.assertEqual(sum(p["calls"] for p in result["providers"]), 2)

    def test_concurrent_store_change_marks_only_that_snapshot_stale(self):
        self.database("""
            INSERT INTO sessions (id, billing_provider, model, api_call_count) VALUES ('s','p','m',1);
        """)
        stamp = spend._stamp(self.home)
        with patch.object(spend, "_stamp", side_effect=[stamp, ("changed",)]):
            self.assertTrue(spend.provider_spend(self.home)["stale"])
        self.assertFalse(spend.provider_spend(self.home)["stale"])

    def test_linked_store_is_unavailable(self):
        self.database("")
        other = self.home / "other.db"
        self.path.rename(other)
        symlink_or_skip(self.path, other)
        self.assertTrue(spend.provider_spend(self.home)["unavailable"])

    def test_incomplete_wal_bad_schema_and_busy_reader_are_unavailable(self):
        self.database("")
        self.assertEqual(spend.provider_spend(self.home)["providers"], [])
        wal = self.home / "state.db-wal"
        wal.touch()
        self.assertTrue(spend.provider_spend(self.home)["unavailable"])
        wal.unlink()
        self.path.write_bytes(b"not SQLite")
        self.assertTrue(spend.provider_spend(self.home)["unavailable"])
        with patch.object(spend.stores, "_store", side_effect=sqlite3.OperationalError("private busy")):
            result = spend.provider_spend(self.home)
        self.assertTrue(result["unavailable"])
        self.assertIsNone(result["as_of"])
        self.assertNotIn("private", json.dumps(result))
