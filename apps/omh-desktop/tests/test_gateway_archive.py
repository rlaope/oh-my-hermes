"""Local gateway archive across Hermes profiles, exercising the real SQLite reader."""

from pathlib import Path
import json
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "adapter"))

import gateway_archive as archive


SLACK = {"platform": "slack", "chat_type": "group", "chat_name": "Release", "chat_id": "C1234",
         "scope_id": "T1234", "thread_id": "1791234567.000001", "user_id": "secret-user-id"}


class GatewayArchiveTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.db = sqlite3.connect(self.home / "state.db")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY, source TEXT, created_source TEXT, session_key TEXT, origin_json TEXT,
                title TEXT, model TEXT, display_name TEXT, hidden INTEGER, archived INTEGER,
                model_config TEXT, last_activity_at REAL, message_count INTEGER, chat_id TEXT, thread_id TEXT
            );
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, timestamp REAL,
                active INTEGER DEFAULT 1, compacted INTEGER DEFAULT 0, _compressed_summary INTEGER,
                display_kind TEXT, display_metadata TEXT, tool_calls TEXT,
                platform_message_id TEXT, message_uid TEXT, reasoning TEXT DEFAULT 'secret-reasoning'
            );
            CREATE INDEX recent ON messages(session_id, timestamp);
            CREATE TABLE gateway_routing(session_key TEXT, entry_json TEXT);
        """)
        self.client = archive.GatewayArchive({"bot": self.home})

    def session(self, sid, origin=SLACK, source=None, **attributes):
        values = {"id": sid, "source": source or origin["platform"], "session_key": f"key-{sid}",
                  "origin_json": json.dumps(origin), "title": sid, "model": "model-a", **attributes}
        self.insert("sessions", values)

    def message(self, sid, at, text, role="user", **attributes):
        self.insert("messages", {"session_id": sid, "role": role, "timestamp": at, "content": text, **attributes})

    def insert(self, table, values):
        with self.db:
            self.db.execute(f"INSERT INTO {table} ({','.join(values)}) VALUES ({','.join('?' for _ in values)})",
                            list(values.values()))

    def test_group_continuations_sort_by_visible_activity_and_keep_profile_and_scope_distinct(self):
        self.session("first", last_activity_at=80000, session_key="key-latest")
        self.message("first", 7, "Question", platform_message_id="1791234567.000005")
        self.session("latest")
        self.message("latest", 7, "Question", platform_message_id="1791234567.000005")
        self.message("latest", 12, "Answer", "assistant")
        self.message("first", 99, "secret", "tool")
        self.session("other", {**SLACK, "scope_id": "T4321"})
        self.message("other", 9, "Another team")
        self.session("discord", {"platform": "discord", "chat_id": "1234", "guild_id": "321",
                                 "thread_id": "4321", "message_id": "222", "chat_type": "thread"})
        self.message("discord", 17, "Discord channel", display_metadata='{"sender_name":"Dev"}')
        result = self.client.snapshot()
        self.assertEqual(result["issues"], 0)
        self.assertFalse(result["truncated"])
        discord, slack, other = result["threads"]
        self.assertEqual([discord["updated"], slack["updated"], other["updated"]], [17, 12, 9])
        self.assertEqual(discord["url"], "https://discord.com/channels/321/4321")
        self.assertEqual((discord["chat_id"], discord["thread_id"]), ("1234", "4321"))
        self.assertEqual(self.client.history(discord["id"])["messages"][0]["author"], "Dev")
        self.assertEqual(slack["url"], "https://app.slack.com/client/T1234/C1234/thread/C1234-1791234567.000001")
        self.assertEqual((slack["chat_id"], slack["thread_id"]), ("C1234", "1791234567.000001"))
        self.assertEqual(slack["count"], 2)
        self.assertEqual(slack["title"], "latest")
        self.assertEqual(slack["preview"], "Answer")
        self.assertEqual(slack["channel"], "Release")
        page = self.client.history(slack["id"])
        self.assertEqual([m["text"] for m in page["messages"]], ["Question", "Answer"])
        self.assertEqual(page["url"], slack["url"])
        self.assertIsNone(page["before"])
        self.assertNotIn("secret", json.dumps([page, result]))
        rebuilt = archive.GatewayArchive({"bot": self.home})
        self.assertEqual(rebuilt.snapshot(), result)
        self.assertNotEqual(archive.GatewayArchive({"other": self.home}).snapshot()["threads"][1]["id"], slack["id"])

    def test_separate_participants_and_local_resumes_keep_their_original_route(self):
        self.session("one", session_key="group:user1")
        self.message("one", 1, "First")
        self.session("two", session_key="group:user2")
        self.message("two", 2, "Second")
        self.session("resume", source="local", created_source="slack", session_key="group:user1")
        self.message("resume", 3, "Local continuation")
        self.session("wrong", source="local", created_source="discord")
        self.message("wrong", 4, "Mismatched origin")
        a, b = self.client.snapshot()["threads"]
        self.assertEqual(a["count"], 2)
        self.assertEqual(a["platform"], "slack")
        self.assertEqual([m["text"] for m in self.client.history(a["id"])["messages"]],
                         ["First", "Local continuation"])
        self.assertEqual([m["text"] for m in self.client.history(b["id"])["messages"]], ["Second"])

    def test_hidden_local_automation_and_private_message_fields_never_reach_ui(self):
        for i, attrs in enumerate([{"hidden": 1}, {"archived": 1}, {"source": "cli"}, {"source": "kanban"},
                                   {"source": "tui"}, {"created_source": "desktop"}, {"source": "webhook"},
                                   {"model_config": '{"_delegate_from":"parent"}'}]):
            self.session(str(i), **attrs)
            self.message(str(i), 99, "secret")
        self.session("open")
        self.message("open", 1, "\x00json:" + json.dumps([
            {"type": "text", "text": "Picture"}, {"type": "image_url", "image_url": {"url": "secret-image"}}]))
        self.message("open", 2, "Public\n<omh-context>\n[System note: automated OMH context, secret")
        self.message("open", 3, "[Thread context — prior messages in this thread ...]\nsecret\n"
                     "[End of thread context]\n\nNew question")
        self.message("open", 4, "Earlier", "assistant", active=0, compacted=1)
        self.message("open", 5, "Final", "assistant")
        self.message("open", 6, None)
        self.message("open", 7, "")
        self.message("open", 8, "[System: secret]")
        self.message("open", 9, "secret", "tool")
        self.message("open", 10, "secret", "assistant", tool_calls='[{"name":"private"}]')
        for attrs in ({"display_kind": "internal_notification"}, {"active": 0}, {"display_kind": "hidden"},
                      {"_compressed_summary": 1}, {"display_metadata": '{"model_only":true}'}):
            self.message("open", 11, "secret", **attrs)
        for _ in range(35):
            self.message("open", 12, "secret", display_metadata='{"model_only":true}')
        result = self.client.snapshot()
        self.assertEqual(len(result["threads"]), 1)
        row = result["threads"][0]
        self.assertEqual(row["preview"], "Final")
        page = self.client.history(row["id"])
        self.assertNotIn("secret", json.dumps([result, page]))
        self.assertEqual([m["text"] for m in page["messages"]],
                         ["Picture\n[image]", "Public", "New question", "Earlier", "Final"])

    def test_older_omh_without_visible_session_filters_and_revalidates_continuations(self):
        # The remote reader runs under the host's installed OMH, not Desktop's version.
        legacy = SimpleNamespace(_store=archive.stores._store, _columns=archive.stores._columns)
        for sid, attrs in (("open", {"model_config": "legacy non-JSON"}),
                           ("hidden", {"hidden": 1}), ("archived", {"archived": 1}),
                           ("child", {"model_config": '{"_delegate_from":"parent"}'})):
            self.session(sid, session_key="one-route", **attrs)
            self.message(sid, 1 if sid == "open" else 2, sid)
        with patch.object(archive, "stores", legacy):
            result = self.client.snapshot()
            self.assertEqual(result["issues"], 0)
            thread, = result["threads"]
            self.assertEqual((thread["preview"], thread["count"]), ("open", 1))
            page = self.client.history(thread["id"])
            self.assertEqual([m["text"] for m in page["messages"]], ["open"])
            with self.db:
                self.db.execute("UPDATE sessions SET archived=1 WHERE id='open'")
            with self.assertRaises(ValueError):
                self.client.history(thread["id"])
            self.assertEqual(self.client.snapshot()["threads"], [])

    def test_installed_visibility_filter_remains_authoritative_when_present(self):
        self.session("filtered")
        self.message("filtered", 1, "Invisible")
        with patch.object(archive.stores, "visible_session", create=True,
                          return_value=" AND s.id != 'filtered'") as visibility:
            result = self.client.snapshot()
            visibility.assert_called_once()
            self.assertEqual(result["issues"], 0)
            self.assertEqual(result["threads"], [])

    def test_wal_reads_changed_profile_only_and_refuses_hidden_or_replaced_store(self):
        self.db.execute("PRAGMA journal_mode=WAL")
        self.session("live")
        self.message("live", 1, "One")
        with patch.object(archive, "_index", wraps=archive._index) as reader:
            row = self.client.snapshot()["threads"][0]
            self.assertEqual(self.client.snapshot()["threads"][0], row)
            self.assertEqual(reader.call_count, 1)
            self.message("live", 2, "Two")
            changed = self.client.snapshot()["threads"][0]
            self.assertEqual(changed["preview"], "Two")
            self.assertEqual(changed["id"], row["id"])
            self.assertEqual(reader.call_count, 2)
        with self.db:
            self.db.execute("UPDATE sessions SET hidden=1")
        with self.assertRaises(ValueError):
            self.client.history(row["id"])
        self.assertEqual(self.client.snapshot()["threads"], [])
        with self.assertRaises(ValueError):
            self.client.history("live")
        with self.db:
            self.db.execute("UPDATE sessions SET hidden=0")
        self.client.snapshot()
        self.db.close()
        original = self.home / "state.db"
        original.rename(self.home / "before.db")
        original.touch()
        with self.assertRaises(ValueError):
            self.client.history(row["id"])

    def test_cursor_bound_to_conversation_and_stable_with_new_activity_and_equal_timestamps(self):
        self.session("a")
        self.session("b", {**SLACK, "thread_id": "1791234567.000002"})
        self.message("b", 2, "Other")
        for i in range(archive._PAGE + 3):
            self.message("a", 3, str(i))
        a, b = self.client.snapshot()["threads"]
        fresh = self.client.history(a["id"])
        self.assertEqual(len(fresh["messages"]), archive._PAGE)
        self.assertIsInstance(fresh["before"], str)
        self.message("a", 4, "New message")
        self.client.snapshot()
        older = self.client.history(a["id"], fresh["before"])
        self.assertEqual([m["text"] for m in older["messages"]], ["0", "1", "2"])
        self.assertIsNone(older["before"])
        with self.assertRaises(ValueError):
            self.client.history(b["id"], fresh["before"])
        with self.assertRaises(ValueError):
            self.client.history(a["id"], "../../secret")

    def test_route_fallback_telegram_private_link_and_invalid_destination(self):
        self.session("tg", None, "gateway")
        self.insert("gateway_routing", {"session_key": "key-tg", "entry_json": json.dumps({
            "session_id": "tg", "origin": {"platform": "telegram", "chat_id": "-100123456", "chat_type": "group"},
        })})
        self.message("tg", 10, "Telegram", platform_message_id="876")
        self.session("dm", {"platform": "telegram", "chat_id": "12345", "chat_type": "dm"})
        self.message("dm", 9, "Private", platform_message_id="765")
        self.session("unsafe", {**SLACK, "scope_id": "T123/path", "url": "https://invalid.test"})
        self.message("unsafe", 8, "No link")
        self.session("old", None, "gateway")
        self.insert("gateway_routing", {"session_key": "key-old", "entry_json": json.dumps({
            "session_id": "different", "origin": SLACK,
        })})
        self.message("old", 7, "Unrelated")
        tg, dm, bad = self.client.snapshot()["threads"]
        self.assertEqual(tg["url"], "https://t.me/c/123456/876")
        self.assertEqual(tg["link_kind"], "message")
        self.assertEqual((tg["chat_id"], tg["thread_id"]), ("-100123456", ""))
        self.assertEqual((dm["chat_id"], dm["thread_id"]), ("12345", ""))
        self.assertEqual(dm["url"], "")
        self.assertEqual(bad["url"], "")

    def test_only_complete_recorded_platform_ids_are_available_for_copy(self):
        cases = [
            ({"platform": "discord", "chat_type": "thread", "chat_id": 1234567890123456789},
             ("1234567890123456789", "1234567890123456789")),
            ({"platform": "matrix", "chat_id": "!room:example.org", "thread_id": "$abc_XYe.9"},
             ("!room:example.org", "$abc_XYe.9")),
            ({"platform": "telegram", "chat_id": -10081234567, "thread_id": 456}, ("-10081234567", "456")),
            ({"platform": "discord", "guild_id": 123, "message_id": 456}, ("", "")),
            ({**SLACK, "chat_id": "C123\ninjected", "thread_id": "https://example.org"}, ("", "")),
            ({"platform": "matrix", "chat_id": "https://untrusted.test", "thread_id": "t" * 257}, ("", "")),
        ]
        for index, (origin, _) in enumerate(cases):
            self.session(str(index), origin)
            self.message(str(index), index + 1, "Hello")
        rows = self.client.snapshot()["threads"]
        self.assertEqual([(r["chat_id"], r["thread_id"]) for r in rows], [ids for _, ids in reversed(cases)])

    def test_text_and_result_bounds_keep_the_newest_and_signal_older_rows(self):
        self.session("large")
        self.message("large", 4, "Short")
        self.message("large", 5, "A" * 100000)
        self.session("smaller", {**SLACK, "thread_id": "1791234567.000004"})
        self.message("smaller", 3, "Other")
        with patch.object(archive, "_THREADS", 1), patch.object(archive, "_MAX_PAGE_TEXT", 10000):
            result = self.client.snapshot()
            self.assertTrue(result["truncated"])
            self.assertEqual(len(result["threads"]), 1)
            row = result["threads"][0]
            self.assertEqual(row["updated"], 5)
            self.assertEqual(len(row["preview"]), 220)
            page = self.client.history(row["id"])
            self.assertEqual(page["messages"][0]["text"], "A" * archive._MAX_TEXT + "…")
            self.assertIsNotNone(page["before"])
            older = self.client.history(row["id"], page["before"])
            self.assertEqual([m["text"] for m in older["messages"]], ["Short"])

    def test_minimal_legacy_schema_and_broken_homes_do_not_change_other_stores(self):
        homes = {}
        for name in ("old", "linked", "corrupt", "empty"):
            homes[name] = self.home / name
            homes[name].mkdir()
        db = sqlite3.connect(homes["old"] / "state.db")
        db.executescript("""
            CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, chat_id TEXT);
            CREATE TABLE messages (id INTEGER PRIMARY KEY, role TEXT, content TEXT, timestamp REAL, session_id TEXT);
            INSERT INTO sessions VALUES ('a','matrix','room');
            INSERT INTO messages VALUES (1,'user','Hello',1,'a');
        """)
        db.close()
        (homes["linked"] / "state.db").symlink_to(homes["old"] / "state.db")
        (homes["corrupt"] / "state.db").write_bytes(b"corrupt")
        client = archive.GatewayArchive(homes)
        result = client.snapshot()
        self.assertEqual(result["issues"], 2)
        self.assertEqual(len(result["threads"]), 1)
        old = result["threads"][0]
        self.assertEqual(old["profile"], "old")
        self.assertEqual(client.history(old["id"])["messages"][0]["text"], "Hello")
        self.assertEqual([f.name for f in homes["old"].iterdir()], ["state.db"])
        self.assertEqual(list(homes["empty"].iterdir()), [])


if __name__ == "__main__":
    unittest.main()
