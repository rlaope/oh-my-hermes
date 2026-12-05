"""Regression tests for OMH-only `New` badge and stock-compatible seen receipts."""

from contextlib import closing
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest import mock

from _tui_lines import line_text
from test_tui_modes import make_app

from omh.tui.gateway import Event
from omh.tui.keys import DOWN, Key
from omh.tui.profile_sessions import Inventory, RenderedRowProof, ack_rendered_rows
from omh.tui.session_picker import SessionPicker, SessionRow
from omh.tui.session_seen_store import (
    SeenScope,
    SeenWatermark,
    SessionSeenStore,
    seen_db_path,
)
from omh.tui.theme import DEFAULT_THEME
from omh.tui.transcript import BLOCK_CAP, Transcript
from omh.tui.width import line_width

STOCK_SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
CREATE TABLE sessions (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    user_id TEXT,
    profile_name TEXT,
    created_source TEXT,
    chat_id TEXT,
    model TEXT,
    model_config TEXT,
    system_prompt TEXT,
    parent_session_id TEXT,
    started_at REAL NOT NULL,
    ended_at REAL,
    end_reason TEXT,
    message_count INTEGER DEFAULT 0,
    tool_call_count INTEGER DEFAULT 0,
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    cache_read_tokens INTEGER DEFAULT 0,
    cache_write_tokens INTEGER DEFAULT 0,
    reasoning_tokens INTEGER DEFAULT 0,
    billing_provider TEXT,
    billing_base_url TEXT,
    billing_mode TEXT,
    estimated_cost_usd REAL,
    actual_cost_usd REAL,
    cost_status TEXT,
    title TEXT,
    last_activity_at REAL,
    hidden INTEGER DEFAULT 0,
    archived INTEGER DEFAULT 0
);
CREATE TABLE messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    role TEXT NOT NULL,
    content TEXT,
    tool_call_id TEXT,
    tool_calls TEXT,
    tool_name TEXT,
    timestamp REAL NOT NULL,
    token_count INTEGER,
    finish_reason TEXT,
    reasoning TEXT,
    reasoning_details TEXT,
    codex_reasoning_items TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    compacted INTEGER NOT NULL DEFAULT 0,
    _compressed_summary INTEGER NOT NULL DEFAULT 0,
    display_kind TEXT,
    display_metadata TEXT,
    display_identity BLOB,
    display_order INTEGER,
    message_uid TEXT,
    absorbed_message_uids TEXT
);
CREATE INDEX idx_sessions_parent ON sessions(parent_session_id);
CREATE INDEX idx_messages_session_id ON messages(session_id, id);
CREATE INDEX idx_messages_session_active ON messages(session_id, active, timestamp);
CREATE INDEX idx_messages_display_identity ON messages(session_id, display_identity, display_order);
CREATE TABLE state_meta (key TEXT PRIMARY KEY, value TEXT);
"""


def create_stock_store(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript(STOCK_SCHEMA_SQL)
    return db


def insert_session(
    db: sqlite3.Connection,
    sid: str,
    title: str,
    *,
    source: str = "tui",
    started_at: float = 100.0,
    activity: float = 200.0,
    parent: str | None = None,
    ended: str | None = None,
    message_count: int = 1,
) -> None:
    db.execute(
        "INSERT INTO sessions (id, source, created_source, chat_id, parent_session_id,"
        " started_at, ended_at, end_reason, message_count, title, last_activity_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (sid, source, source, sid, parent, started_at, activity if ended else None, ended, message_count, title, activity),
    )


def insert_message(
    db: sqlite3.Connection,
    sid: str,
    role: str,
    content: str,
    *,
    msg_id: int | None = None,
    timestamp: float = 200.0,
    active: int = 1,
    compacted: int = 0,
    compressed_summary: int = 0,
    display_kind: str | None = None,
    display_metadata: str | None = None,
    display_identity: bytes | str | None = None,
    message_uid: str | None = None,
) -> int:
    uid = message_uid if message_uid is not None else f"uid-{sid}-{msg_id or timestamp}-{role}"
    ident: bytes | str = (
        display_identity
        if display_identity is not None
        else hashlib.sha256(f"ident-{uid}".encode("utf-8")).digest()
    )
    if msg_id is not None:
        db.execute(
            "INSERT INTO messages (id, session_id, role, content, timestamp, active, compacted,"
            " _compressed_summary, display_kind, display_metadata, display_identity, message_uid)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (msg_id, sid, role, content, timestamp, active, compacted, compressed_summary,
             display_kind, display_metadata, ident, uid),
        )
        return msg_id
    cur = db.execute(
        "INSERT INTO messages (session_id, role, content, timestamp, active, compacted,"
        " _compressed_summary, display_kind, display_metadata, display_identity, message_uid)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (sid, role, content, timestamp, active, compacted, compressed_summary,
         display_kind, display_metadata, ident, uid),
    )
    return int(cur.lastrowid)


class SessionNewActivityTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = self.enterContext(TemporaryDirectory(dir=Path.cwd(), prefix=".test-session-new-"))
        self.root = Path(temp) / ".hermes"
        self.omh_home = Path(temp) / ".omh"
        self.default_db = self.root / "state.db"
        self.work_db = self.root / "profiles" / "work" / "state.db"
        (self.root / "profiles" / "work" / ".hermes_profile").parent.mkdir(parents=True, exist_ok=True)
        (self.root / "profiles" / "work" / ".hermes_profile").write_text("work\n")
        self.env = {
            "HERMES_HOME": str(self.root),
            "OMH_HOME": str(self.omh_home),
            "USER": "tester",
        }

    def _row_for(self, inventory: Inventory, profile: str, sid: str) -> SessionRow:
        for row in inventory.rows:
            if row.profile == profile and sid in row.lineage:
                return row
        self.fail(f"missing row for ({profile}, {sid})")

    def test_first_open_unmarked_then_ack_and_new_reply_lifecycle(self) -> None:
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "Alpha")
            m1 = insert_message(db, "s1", "user", "hi", msg_id=1, timestamp=101)
            m2 = insert_message(db, "s1", "assistant", "hello", msg_id=2, timestamp=102)
            db.commit()

        # Unopened session has no receipt -> unmarked.
        inv1 = Inventory.read(self.env)
        self.assertFalse(self._row_for(inv1, "default", "s1").unseen)

        # Foreground ack of rendered rows marks s1 up to first_id=2.
        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="s1", row_ids=[m1, m2]))
        inv2 = Inventory.read(self.env)
        self.assertFalse(self._row_for(inv2, "default", "s1").unseen)

        # New visible assistant reply arrives -> unseen=True.
        with closing(sqlite3.connect(self.default_db)) as db:
            m3 = insert_message(db, "s1", "assistant", "follow up", msg_id=3, timestamp=103)
            db.commit()
        inv3 = Inventory.read(self.env)
        self.assertTrue(self._row_for(inv3, "default", "s1").unseen)

        # Ack of m3 clears unseen.
        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="s1", row_ids=[m3]))
        inv4 = Inventory.read(self.env)
        self.assertFalse(self._row_for(inv4, "default", "s1").unseen)

    def test_counterexample_1_in_place_compaction_without_new_messages(self) -> None:
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "Compacted")
            insert_message(db, "s1", "user", "q1", msg_id=1, timestamp=101, display_identity="id-1")
            insert_message(db, "s1", "assistant", "a1", msg_id=2, timestamp=102, display_identity="id-2")
            db.commit()

        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="s1", row_ids=[1, 2]))

        # Simulate in-place compaction: ids 1,2 marked active=0, compacted=1; carrier id=3; protected-tail copy id=4.
        with closing(sqlite3.connect(self.default_db)) as db:
            db.execute("UPDATE messages SET active = 0, compacted = 1 WHERE id IN (1, 2)")
            insert_message(db, "s1", "user", "[CONTEXT COMPACTION]: summary", msg_id=3, timestamp=103,
                           compressed_summary=1, display_identity="id-3")
            insert_message(db, "s1", "assistant", "a1", msg_id=4, timestamp=102,
                           active=1, display_identity="id-2", message_uid="uid-copy-4")
            db.commit()

        inv = Inventory.read(self.env)
        self.assertFalse(self._row_for(inv, "default", "s1").unseen)

    def test_counterexample_2_and_3_compression_rotation_and_new_reply(self) -> None:
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "Rotated", activity=200)
            insert_message(db, "s1", "user", "q1", msg_id=1, timestamp=101, display_identity="id-1")
            insert_message(db, "s1", "assistant", "a1", msg_id=2, timestamp=102, display_identity="id-2")
            db.commit()

        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="s1", row_ids=[1, 2]))

        # Rotate s1 -> s2 with protected-tail copy id=5 (same display_identity as id=2).
        with closing(sqlite3.connect(self.default_db)) as db:
            db.execute("UPDATE sessions SET end_reason = 'compression', ended_at = 250 WHERE id = 's1'")
            insert_session(db, "s2", "Rotated", activity=300, parent="s1")
            insert_message(db, "s2", "assistant", "a1", msg_id=5, timestamp=102,
                           active=1, display_identity="id-2", message_uid="uid-copy-5")
            db.commit()

        inv1 = Inventory.read(self.env)
        self.assertFalse(self._row_for(inv1, "default", "s2").unseen)

        # Now s2 appends a genuinely new assistant reply id=6 -> unseen=True, cleared after ack.
        with closing(sqlite3.connect(self.default_db)) as db:
            insert_message(db, "s2", "assistant", "brand new reply", msg_id=6, timestamp=305, display_identity="id-6")
            db.commit()

        inv2 = Inventory.read(self.env)
        self.assertTrue(self._row_for(inv2, "default", "s2").unseen)

        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="s2", row_ids=[6]))
        inv3 = Inventory.read(self.env)
        self.assertFalse(self._row_for(inv3, "default", "s2").unseen)

    def test_counterexample_4_display_noise_stays_unmarked(self) -> None:
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "Noisy")
            insert_message(db, "s1", "user", "q1", msg_id=1, timestamp=101)
            insert_message(db, "s1", "assistant", "a1", msg_id=2, timestamp=102)
            db.commit()

        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="s1", row_ids=[1, 2]))

        with closing(sqlite3.connect(self.default_db)) as db:
            insert_message(db, "s1", "tool", "tool output", msg_id=3, timestamp=103)
            insert_message(db, "s1", "user", "hidden prompt", msg_id=4, timestamp=104, display_kind="hidden")
            insert_message(db, "s1", "assistant", "internal", msg_id=5, timestamp=105,
                           display_metadata='{"model_only": true}')
            insert_message(db, "s1", "assistant", "   \n  ", msg_id=6, timestamp=106)
            insert_message(db, "s1", "user", "[CONTEXT SUMMARY]: handoff", msg_id=7, timestamp=107,
                           compressed_summary=1)
            db.commit()

        inv = Inventory.read(self.env)
        self.assertFalse(self._row_for(inv, "default", "s1").unseen)

    def test_counterexample_5_rewind_without_and_with_new_reply(self) -> None:
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "Rewind")
            insert_message(db, "s1", "user", "q1", msg_id=1, timestamp=101)
            insert_message(db, "s1", "assistant", "a1", msg_id=2, timestamp=102)
            insert_message(db, "s1", "user", "q2", msg_id=3, timestamp=103)
            insert_message(db, "s1", "assistant", "a2", msg_id=4, timestamp=104)
            db.commit()

        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="s1", row_ids=[1, 2, 3, 4]))

        # Rewind to id=2 without new reply -> unseen=False.
        with closing(sqlite3.connect(self.default_db)) as db:
            db.execute("UPDATE messages SET active = 0, compacted = 0 WHERE id IN (3, 4)")
            db.commit()
        inv1 = Inventory.read(self.env)
        self.assertFalse(self._row_for(inv1, "default", "s1").unseen)

        # New reply after rewind -> unseen=True.
        with closing(sqlite3.connect(self.default_db)) as db:
            insert_message(db, "s1", "assistant", "new branch reply", msg_id=5, timestamp=105)
            db.commit()
        inv2 = Inventory.read(self.env)
        self.assertTrue(self._row_for(inv2, "default", "s1").unseen)

    def test_counterexample_6_cross_store_inode_and_anchor_collision_fail_closed(self) -> None:
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "Original")
            insert_message(db, "s1", "user", "q1", msg_id=1, timestamp=101,
                           display_identity="orig-1", message_uid="orig-uid-1")
            insert_message(db, "s1", "assistant", "a1", msg_id=2, timestamp=102,
                           display_identity="orig-2", message_uid="orig-uid-2")
            db.commit()

        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="s1", row_ids=[1, 2]))

        # Overwrite anchor row in-place on the same inode with a different message_uid and display_identity.
        with closing(sqlite3.connect(self.default_db)) as db:
            db.execute("UPDATE messages SET message_uid = 'other-uid', display_identity = 'other-ident' WHERE id = 2")
            insert_message(db, "s1", "assistant", "new in restored db", msg_id=3, timestamp=103)
            db.commit()
        inv_anchor = Inventory.read(self.env)
        self.assertFalse(self._row_for(inv_anchor, "default", "s1").unseen)

        # Restore original anchor, then copy state.db to a new inode -> new (st_dev, st_ino) fails closed.
        with closing(sqlite3.connect(self.default_db)) as db:
            db.execute("UPDATE messages SET message_uid = 'orig-uid-2', display_identity = 'orig-2' WHERE id = 2")
            db.commit()
        copy_path = self.default_db.with_name("state.db.copy")
        shutil.copyfile(self.default_db, copy_path)
        copy_path.replace(self.default_db)
        inv_inode = Inventory.read(self.env)
        self.assertFalse(self._row_for(inv_inode, "default", "s1").unseen)

    def test_remote_gateway_and_legacy_schema_fail_closed(self) -> None:
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "Default")
            insert_message(db, "s1", "assistant", "hi", msg_id=1, timestamp=101)
            db.commit()

        # Remote / mismatched HERMES_HOME must fail closed for gateway acks.
        remote_env = {**self.env, "HERMES_HOME": str(self.root / "profiles" / "work")}
        self.assertFalse(ack_rendered_rows(remote_env, profile="default", session_id="s1", row_ids=[1]))

        # Legacy store without display_identity / message_uid fails closed.
        with closing(sqlite3.connect(self.work_db)) as db:
            db.executescript("""
                CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, chat_id TEXT, title TEXT,
                    started_at REAL, last_activity_at REAL, message_count INT);
                CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, timestamp REAL);
                INSERT INTO sessions VALUES ('w1', 'tui', 'w1', 'Legacy', 100, 200, 1);
                INSERT INTO messages VALUES (1, 'w1', 'assistant', 'hello', 200);
            """)
            db.commit()
        work_env = {**self.env, "HERMES_HOME": str(self.work_db.parent)}
        self.assertFalse(ack_rendered_rows(work_env, profile="work", session_id="w1", row_ids=[1]))

    def test_legacy_seen_db_schema_upgrades_cleanly(self) -> None:
        db_path = seen_db_path(self.omh_home)
        assert db_path is not None
        db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(db_path)) as legacy:
            legacy.executescript("""
                CREATE TABLE seen_receipts (
                    os_user TEXT NOT NULL,
                    authority_root TEXT NOT NULL,
                    profile TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    seen_append_id INTEGER NOT NULL,
                    PRIMARY KEY (os_user, authority_root, profile, conversation_id)
                );
                INSERT INTO seen_receipts VALUES ('tester', '/tmp', 'default', 's1', 99);
            """)
            legacy.commit()

        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "Alpha")
            insert_message(db, "s1", "assistant", "hello", msg_id=1, timestamp=101)
            db.commit()

        # Legacy receipt DB is ignored on read (fails closed) and cleanly rebuilt on first valid ack.
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s1").unseen)
        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="s1", row_ids=[1]))

    def _make_app(self, environ: dict[str, str] | None = None):
        app, client = make_app(environ=self.env if environ is None else environ)
        self.addCleanup(lambda: app.seen_store.close(wait=True) if app.seen_store is not None else None)
        return app, client

    def _set_size(self, app, cols: int, rows: int) -> None:
        app.terminal.screen.resize(rows, cols)
        app.size = (cols, rows)

    def test_app_end_to_end_resume_live_turn_read_only_and_race_guards(self) -> None:
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "Resumed", activity=200)
            insert_message(db, "s1", "user", "q1", msg_id=1, timestamp=101)
            insert_message(db, "s1", "assistant", "a1", msg_id=2, timestamp=102)
            insert_session(db, "s2", "Read-only gateway", activity=150)
            insert_message(db, "s2", "assistant", "ro-1", msg_id=10, timestamp=150)
            db.commit()
        with closing(create_stock_store(self.work_db)) as db:
            insert_session(db, "w1", "Work local", activity=180)
            insert_message(db, "w1", "user", "wq1", msg_id=20, timestamp=180)
            insert_message(db, "w1", "assistant", "wa1", msg_id=21, timestamp=181)
            db.commit()

        app, _client = self._make_app()
        app.launch_profile = "default"
        app.stored_id = "other"

        # 1) Hydrating / omitted resume does NOT ack.
        app._on_session_resumed("s1", {
            "session_id": "live-s1",
            "stored_session_id": "s1",
            "info": {"profile_name": "default"},
            "hydrating": True,
            "messages": [{"role": "assistant", "text": "a1", "row_id": 2}],
        })
        app._render()
        self.assertIsNone(app.last_seen_ack)

        # 2) Full resume acks ONLY rendered rows; if row_id=3 races the render in state.db, it stays unseen!
        with closing(sqlite3.connect(self.default_db)) as db:
            insert_message(db, "s1", "assistant", "raced reply", msg_id=3, timestamp=250)
            db.commit()

        app._on_session_resumed("s1", {
            "session_id": "live-s1-b",
            "stored_session_id": "s1",
            "info": {"profile_name": "default"},
            "messages": [
                {"role": "user", "text": "q1", "row_id": 1},
                {"role": "assistant", "text": "a1", "row_id": 2},
            ],
        })
        # Prepaint: ack must not fire before _render() writes the frame.
        self.assertIsNone(app.last_seen_ack)
        app._render()
        self.assertIsNotNone(app.last_seen_ack)
        self.assertTrue(app.last_seen_ack.result(5))
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

        # 3) Live message.complete without presented reply text does NOT ack row_id=3;
        #    complete=True with rendered text + _render() acks row_id=3.
        prev_ack = app.last_seen_ack
        app._on_event(Event("message.start", "live-s1-b", {}))
        app._on_event(Event("message.complete", "live-s1-b", {
            "status": "complete",
            "persisted_turn": {"row_ids": [3], "final_assistant_row_id": 3, "complete": True},
        }))
        app._render()
        self.assertIs(app.last_seen_ack, prev_ack)
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

        app._on_event(Event("message.start", "live-s1-b", {}))
        app._on_event(Event("message.delta", "live-s1-b", {"text": "raced reply"}))
        app._on_event(Event("message.complete", "live-s1-b", {
            "status": "complete",
            "text": "raced reply",
            "persisted_turn": {"row_ids": [3], "final_assistant_row_id": 3, "complete": True},
        }))
        self.assertIs(app.last_seen_ack, prev_ack)
        app._render()
        self.assertIsNot(app.last_seen_ack, prev_ack)
        self.assertTrue(app.last_seen_ack.result(5))
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

        # 4) Read-only local transcript (Inventory.transcript -> _show_session_history(local=True)) acks w1 after pager paint.
        inv = Inventory.read(self.env)
        work_row = self._row_for(inv, "work", "w1")
        local_res = inv.transcript(self.env, work_row.local)
        prev_ack = app.last_seen_ack
        app._show_session_history(work_row, local_res, local=True)
        self.assertIs(app.last_seen_ack, prev_ack)
        app._render()
        self.assertIsNot(app.last_seen_ack, prev_ack)
        self.assertTrue(app.last_seen_ack.result(5))
        app._leave_pager()

        with closing(sqlite3.connect(self.work_db)) as db:
            insert_message(db, "w1", "assistant", "new work reply", msg_id=22, timestamp=290)
            db.commit()
        self.assertTrue(self._row_for(Inventory.read(self.env), "work", "w1").unseen)

        # 5) Empty read-only open does NOT ack s2.
        app.last_seen_ack = None
        ro_row = SessionRow("s2", "Read-only gateway", "", 100, 1, 150, resumable=False, profile="default")
        app._show_session_history(ro_row, {"session_id": "s2", "rows": []})
        self.assertIsNone(app.last_seen_ack)

        # Non-empty read-only gateway open acks s2 only after pager paint.
        app._show_session_history(ro_row, {
            "session_id": "s2",
            "rows": [{"role": "assistant", "text": "ro-1", "row_id": 10}],
        })
        self.assertIsNone(app.last_seen_ack)
        app._render()
        self.assertIsNotNone(app.last_seen_ack)
        self.assertTrue(app.last_seen_ack.result(5))
        app._leave_pager()
        with closing(sqlite3.connect(self.default_db)) as db:
            insert_message(db, "s2", "assistant", "ro-2", msg_id=11, timestamp=295)
            db.commit()
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s2").unseen)

    def test_picker_badge_rendering_merge_and_unchanged_order(self) -> None:
        r1 = SessionRow("s1", "First", "", 100, 1, 300, source="tui", profile="default",
                        lineage=frozenset({"s1"}), unseen=False)
        r2 = SessionRow("s2", "Second with a very long title that must truncate cleanly", "", 100, 1, 200,
                        source="tui", profile="default", lineage=frozenset({"s2"}), unseen=True)
        r3 = SessionRow("s3", "Third current", "", 100, 1, 100, source="tui", profile="default",
                        lineage=frozenset({"s3"}), unseen=True)

        # Unseen does not affect sort order (current first, then activity_at desc), and current suppresses New badge.
        picker = SessionPicker([r1, r2, r3], current="s3", profiles=("default",), gateway_profile="default")
        self.assertEqual([r.id for r in picker.visible()], ["s3", "s1", "s2"])

        # Selection alone does not mutate unseen.
        picker.handle_key(Key(DOWN))
        picker.handle_key(Key(DOWN))
        self.assertEqual(picker.selected().id, "s2")
        self.assertTrue(picker.selected().unseen)

        for width in (80, 52, 36):
            lines = picker.lines(width, DEFAULT_THEME, 10, 400)
            self.assertTrue(all(line_width(line) <= width for line in lines))
            rendered = "\n".join(line_text(line) for line in lines)
            self.assertIn("New", rendered)
            # Current session row must not show New.
            current_line = next(line_text(line) for line in lines if "Third current" in line_text(line))
            self.assertNotIn("New", current_line)

        # Merging local unseen=True with gateway unseen=False preserves unseen=True in either order.
        local_unseen = SessionRow("", "Local title", "", 100, 1, 200, resumable=False, source="tui",
                                  profile="default", lineage=frozenset({"s2"}), local=object(), unseen=True)
        gateway_seen = SessionRow("s2", "Gateway title", "", 100, 1, 200, resumable=True, source="tui",
                                  profile="default", lineage=frozenset({"s2"}), unseen=False)
        p_merge = SessionPicker([gateway_seen], current="", profiles=("default",), gateway_profile="default")
        p_merge.add_local(["default"], [local_unseen])
        self.assertTrue(p_merge.visible()[0].unseen)

        # Monotonic ack: older first_id does not regress newer first_id.
        store = SessionSeenStore(seen_db_path(self.omh_home))
        scope = SeenScope("tester", str(self.root.resolve()), "default", 1, 2)
        self.assertTrue(store.ack(scope, "s1", SeenWatermark(5, 5, "u5", "d5")))
        self.assertTrue(store.ack(scope, "s1", SeenWatermark(2, 2, "u2", "d2")))
        got = store.read_receipts_for_store("tester", str(self.root.resolve()), "default", 1, 2, {"k": ["s1"]})
        self.assertEqual(got["k"].first_id, 5)
        store.close()

    def test_live_message_complete_requires_complete_and_presented_reply(self) -> None:
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "Live", activity=200)
            insert_message(db, "s1", "user", "q1", msg_id=1, timestamp=101)
            insert_message(db, "s1", "assistant", "a1", msg_id=2, timestamp=102)
            db.commit()
        app, _ = self._make_app()
        app.launch_profile = "default"
        app._on_session_resumed("s1", {
            "session_id": "live-s1",
            "stored_session_id": "s1",
            "info": {"profile_name": "default"},
            "messages": [{"role": "user", "text": "q1", "row_id": 1}, {"role": "assistant", "text": "a1", "row_id": 2}],
        })
        app._render()
        self.assertTrue(app.last_seen_ack.result(5))

        with closing(sqlite3.connect(self.default_db)) as db:
            insert_message(db, "s1", "user", "q2", msg_id=3, timestamp=201)
            insert_message(db, "s1", "assistant", "a2", msg_id=4, timestamp=202)
            db.commit()

        prev_ack = app.last_seen_ack
        # 1) message.complete WITHOUT message.start and WITHOUT text (resumed _turn_start == 0) must NOT reuse a1 or ack.
        app._on_event(Event("message.complete", "live-s1", {
            "status": "complete",
            "persisted_turn": {"row_ids": [3, 4], "final_assistant_row_id": 4, "complete": True},
        }))
        app._render()
        self.assertIs(app.last_seen_ack, prev_ack)
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

        # 2) Partial persisted_turn (complete=False) even with delta text must not ack.
        app._on_event(Event("message.start", "live-s1", {}))
        app._on_event(Event("message.delta", "live-s1", {"text": "a2"}))
        app._on_event(Event("message.complete", "live-s1", {
            "status": "complete",
            "text": "a2",
            "persisted_turn": {"row_ids": [3, 4], "final_assistant_row_id": 4, "complete": False},
        }))
        app._render()
        self.assertIs(app.last_seen_ack, prev_ack)
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

        # 3) Complete turn with no presented reply text must not ack.
        app._on_event(Event("message.start", "live-s1", {}))
        app._on_event(Event("message.complete", "live-s1", {
            "status": "complete",
            "persisted_turn": {"row_ids": [3, 4], "final_assistant_row_id": 4, "complete": True},
        }))
        app._render()
        self.assertIs(app.last_seen_ack, prev_ack)
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

        # 4) Error / interrupted / partial / paused statuses must not ack even with text + complete=True.
        for bad_payload in (
            {"status": "error", "text": "a2", "error": "boom"},
            {"status": "interrupted", "text": "a2"},
            {"status": "complete", "partial": True, "text": "a2"},
            {"status": "complete", "paused": True, "text": "a2"},
        ):
            app._on_event(Event("message.start", "live-s1", {}))
            app._on_event(Event("message.delta", "live-s1", {"text": "a2"}))
            app._on_event(Event("message.complete", "live-s1", {
                **bad_payload,
                "persisted_turn": {"row_ids": [3, 4], "final_assistant_row_id": 4, "complete": True},
            }))
            app._render()
            self.assertIs(app.last_seen_ack, prev_ack)
            self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

        # 5) Clean message.complete with presented text while pager is open must wait until main screen paints.
        # Only the reply was painted (user row 3 was never painted), so ack must fail closed and keep New.
        app._open_pager("Other", [()])
        app._on_event(Event("message.start", "live-s1", {}))
        app._on_event(Event("message.complete", "live-s1", {
            "status": "complete",
            "text": "a2",
            "persisted_turn": {"row_ids": [3, 4], "final_assistant_row_id": 4, "complete": True},
        }))
        app._render()
        self.assertIs(app.last_seen_ack, prev_ack)
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

        app._leave_pager()
        app._render()
        self.assertIsNot(app.last_seen_ack, prev_ack)
        self.assertFalse(app.last_seen_ack.result(5))
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

        # 6) Positive test on valid paint: when both user row 3 and reply row 4 are painted, New clears.
        prev_ack = app.last_seen_ack
        app.transcript.add_user("q2", known=app.known_slash)
        app._on_event(Event("message.start", "live-s1", {}))
        app._on_event(Event("message.complete", "live-s1", {
            "status": "complete",
            "text": "a2",
            "persisted_turn": {"row_ids": [3, 4], "final_assistant_row_id": 4, "complete": True},
        }))
        app._render()
        self.assertIsNot(app.last_seen_ack, prev_ack)
        self.assertTrue(app.last_seen_ack.result(5))
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

    def test_pager_prepaint_replaced_closed_partial_viewport_and_clipped_rows(self) -> None:
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "sa", "Session A", activity=100)
            insert_message(db, "sa", "assistant", "alpha", msg_id=1, timestamp=100)
            insert_session(db, "sb", "Session B", activity=200)
            insert_message(db, "sb", "assistant", "bravo", msg_id=2, timestamp=200)
            insert_session(db, "sc", "Session C", activity=300)
            for idx in range(1, 9):
                insert_message(db, "sc", "assistant", f"msg-{idx}", msg_id=10 + idx, timestamp=300 + idx)
            insert_session(db, "sd", "Session D", activity=400)
            insert_message(db, "sd", "assistant", "x" * 100, msg_id=20, timestamp=400)
            insert_session(db, "se", "Session E Tall", activity=500)
            insert_message(db, "se", "assistant", "\n".join(f"line-{i}" for i in range(1, 9)), msg_id=30, timestamp=500)
            insert_session(db, "sf", "Session F Truncated", activity=600)
            insert_message(db, "sf", "assistant", "first-ok", msg_id=40, timestamp=600)
            insert_message(db, "sf", "assistant", "second-cut", msg_id=41, timestamp=601)
            insert_message(db, "sf", "assistant", "third-after-cut", msg_id=42, timestamp=602)
            db.commit()

        # Baseline receipts so sa, sc (up to msg 12), se (before tall), sf (at 40) can show unseen.
        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="sa", row_ids=[1]))
        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="sc", row_ids=[11, 12]))
        with closing(sqlite3.connect(self.default_db)) as db:
            insert_message(db, "sa", "assistant", "alpha-2", msg_id=10, timestamp=110)
            db.commit()

        app, _ = self._make_app()
        app.launch_profile = "default"
        self._set_size(app, 80, 10)

        # 1) Replaced pager before first paint: sa must NEVER be acked.
        inv = Inventory.read(self.env)
        row_a = self._row_for(inv, "default", "sa")
        row_b = self._row_for(inv, "default", "sb")
        app._show_session_history(row_a, inv.transcript(self.env, row_a.local), local=True)
        self.assertIsNone(app.last_seen_ack)
        app._show_session_history(row_b, inv.transcript(self.env, row_b.local), local=True)
        self.assertIsNone(app.last_seen_ack)
        app._render()
        self.assertIsNotNone(app.last_seen_ack)
        self.assertTrue(app.last_seen_ack.result(5))
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "sa").unseen)
        app._leave_pager()

        # 2) Closed pager before paint: sa must NEVER be acked.
        prev_ack = app.last_seen_ack
        app._show_session_history(row_a, inv.transcript(self.env, row_a.local), local=True)
        app._leave_pager()
        app._render()
        self.assertIs(app.last_seen_ack, prev_ack)
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "sa").unseen)

        # 2b) Failed terminal write during pager render must NOT fire on_paint or ack sa.
        app._show_session_history(row_a, inv.transcript(self.env, row_a.local), local=True)
        orig_write = app.terminal.write
        def failing_write(_data: str) -> None:
            raise OSError("terminal disconnected")
        app.terminal.write = failing_write
        try:
            with self.assertRaises(OSError):
                app._render()
        finally:
            app.terminal.write = orig_write
        self.assertIs(app.last_seen_ack, prev_ack)
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "sa").unseen)
        app._leave_pager()

        # 3) Partial viewport & non-contiguous jump: sc has 8 messages; height=5 shows only top messages.
        self._set_size(app, 80, 5)
        row_c = self._row_for(inv, "default", "sc")
        app._show_session_history(row_c, inv.transcript(self.env, row_c.local), local=True)
        app._render()
        self.assertTrue(app.last_seen_ack.result(5))
        # Later rows outside viewport -> sc remains unseen.
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "sc").unseen)

        # Jump straight to bottom skipping middle rows -> middle unseen, so sc still unseen.
        app.pager.top = app.pager._last_top(5)
        app._render()
        self.assertTrue(app.last_seen_ack.result(5))
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "sc").unseen)

        # Scroll through middle rows so all contiguous messages are displayed -> now sc clears.
        for top in range(0, app.pager._last_top(5) + 1):
            app.pager.top = top
            app._render()
        self.assertTrue(app.last_seen_ack.result(5))
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "sc").unseen)
        app._leave_pager()

        # 4) Wide line opened at cols=40 wraps cleanly and acks; narrowing an already-open pager
        # (140 -> 40) clips lines and withholds ack until widened back to cols=140.
        self._set_size(app, 140, 24)
        row_d = self._row_for(inv, "default", "sd")
        prev_ack = app.last_seen_ack
        app._show_session_history(row_d, inv.transcript(self.env, row_d.local), local=True)
        self._set_size(app, 40, 24)
        app._render()
        self.assertIs(app.last_seen_ack, prev_ack)
        self._set_size(app, 140, 24)
        app._render()
        self.assertIsNot(app.last_seen_ack, prev_ack)
        self.assertTrue(app.last_seen_ack.result(5))
        app._leave_pager()

        # Reopening at cols=40 wraps the long paragraph to fit 40 columns and acks cleanly.
        self._set_size(app, 40, 24)
        prev_ack = app.last_seen_ack
        app._show_session_history(row_d, inv.transcript(self.env, row_d.local), local=True)
        app._render()
        self.assertIsNot(app.last_seen_ack, prev_ack)
        self.assertTrue(app.last_seen_ack.result(5))
        app._leave_pager()

        # 5) Tall multi-line message (8 lines) in short viewport (rows=5, body=4): does not ack until scrolled through.
        self._set_size(app, 80, 5)
        row_e = self._row_for(inv, "default", "se")
        prev_ack = app.last_seen_ack
        app._show_session_history(row_e, inv.transcript(self.env, row_e.local), local=True)
        app._render()
        self.assertIs(app.last_seen_ack, prev_ack)
        for top in range(1, app.pager._last_top(5) + 1):
            app.pager.top = top
            app._render()
        self.assertIsNot(app.last_seen_ack, prev_ack)
        self.assertTrue(app.last_seen_ack.result(5))
        app._leave_pager()

        # 6) Truncated row acts as barrier: row 40 acks, truncated row 41 and row 42 stay unseen.
        self._set_size(app, 80, 24)
        row_f = SessionRow("sf", "Session F Truncated", "", 600, 3, 602, resumable=False, profile="default")
        prev_ack = app.last_seen_ack
        app._show_session_history(row_f, {
            "session_id": "sf",
            "rows": [
                {"role": "assistant", "text": "first-ok", "row_id": 40, "row_kind": "message"},
                {"role": "assistant", "text": "second-cut", "row_id": 41, "row_kind": "message", "truncated": True},
                {"role": "assistant", "text": "third-after-cut", "row_id": 42, "row_kind": "message"},
            ],
        })
        app._render()
        self.assertIsNot(app.last_seen_ack, prev_ack)
        self.assertTrue(app.last_seen_ack.result(5))
        # Row 40 was acked, rows 41 and 42 were NOT acked -> sf is unseen.
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "sf").unseen)
        app._leave_pager()

    def test_startup_resume_prepaint_and_race_guards(self) -> None:
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "Startup", activity=200)
            insert_message(db, "s1", "user", "q1", msg_id=1, timestamp=101)
            insert_message(db, "s1", "assistant", "a1", msg_id=2, timestamp=102)
            insert_message(db, "s1", "assistant", "raced", msg_id=3, timestamp=103)
            db.commit()

        env = dict(self.env, HERMES_TUI_RESUME="s1")
        app, client = self._make_app(environ=env)
        resume_answer = {
            "session_id": "live-start",
            "stored_session_id": "s1",
            "info": {"profile_name": "default"},
            "messages": [
                {"role": "user", "text": "q1", "row_id": 1},
                {"role": "assistant", "text": "a1", "row_id": 2},
            ],
        }
        client.call = lambda method, params, **_kw: resume_answer  # type: ignore[attr-defined]
        app.startup()
        # Prepaint: must NOT have acked yet.
        self.assertIsNone(app.last_seen_ack)
        app._render()
        self.assertIsNotNone(app.last_seen_ack)
        self.assertTrue(app.last_seen_ack.result(5))
        # Row 3 raced the startup resume payload -> stays unseen.
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

    def test_resume_while_pager_open_does_not_ack_until_main_screen_paints(self) -> None:
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "Resumed", activity=200)
            insert_message(db, "s1", "assistant", "a1", msg_id=1, timestamp=101)
            db.commit()
        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="s1", row_ids=[1]))
        with closing(sqlite3.connect(self.default_db)) as db:
            insert_message(db, "s1", "assistant", "a2", msg_id=2, timestamp=202)
            db.commit()

        app, _ = self._make_app()
        app.launch_profile = "default"
        app._open_pager("Other", [()])
        app._on_session_resumed("s1", {
            "session_id": "live-s1",
            "stored_session_id": "s1",
            "info": {"profile_name": "default"},
            "messages": [{"role": "assistant", "text": "a1", "row_id": 1}, {"role": "assistant", "text": "a2", "row_id": 2}],
        })
        app._render()  # paints pager only, not transcript
        self.assertIsNone(app.last_seen_ack)
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

        app._leave_pager()
        app._render()  # now paints main transcript
        self.assertIsNotNone(app.last_seen_ack)
        self.assertTrue(app.last_seen_ack.result(5))
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

    def test_anchor_requires_both_uid_display_identity_lineage_and_visibility(self) -> None:
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "Anchor", activity=200)
            insert_session(db, "s_other", "Other", activity=150)
            insert_message(db, "s1", "assistant", "a1", msg_id=1, message_uid="u1", display_identity="d1", timestamp=101)
            db.commit()
        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="s1", row_ids=[1]))
        with closing(sqlite3.connect(self.default_db)) as db:
            insert_message(db, "s1", "assistant", "a2", msg_id=2, message_uid="u2", display_identity="d2", timestamp=202)
            db.commit()
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

        # Mismatched UID only -> fail closed.
        with closing(sqlite3.connect(self.default_db)) as db:
            db.execute("UPDATE messages SET message_uid = 'other-uid' WHERE id = 1")
            db.commit()
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

        # Restored UID, mismatched display_identity only -> fail closed.
        with closing(sqlite3.connect(self.default_db)) as db:
            db.execute("UPDATE messages SET message_uid = 'u1', display_identity = 'other-ident' WHERE id = 1")
            db.commit()
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

        # Restored identity, anchor moved to unrelated session outside lineage -> fail closed.
        with closing(sqlite3.connect(self.default_db)) as db:
            db.execute("UPDATE messages SET display_identity = 'd1', session_id = 's_other' WHERE id = 1")
            db.commit()
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

        # Restored session_id, anchor marked hidden -> fail closed.
        with closing(sqlite3.connect(self.default_db)) as db:
            db.execute("UPDATE messages SET session_id = 's1', display_kind = 'hidden' WHERE id = 1")
            db.commit()
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

    def test_seen_store_shutdown_graceful_pending_writes_and_post_close_submit(self) -> None:
        store = SessionSeenStore(seen_db_path(self.omh_home))
        scope = SeenScope("tester", str(self.root.resolve()), "default", 1, 2)
        started = threading.Event()
        release = threading.Event()

        def slow_write() -> bool:
            started.set()
            release.wait(2.0)
            return store.ack(scope, "s1", SeenWatermark(4, 4, "u4", "d4"))

        fut = store.submit(slow_write)
        self.assertIsNotNone(fut)
        self.assertTrue(started.wait(2.0))
        release.set()
        store.close(wait=True)
        self.assertTrue(fut.result(2.0))
        # Post-close submit must fail closed cleanly with None rather than raising RuntimeError.
        self.assertIsNone(store.submit(lambda: True))
        got = store.read_receipts_for_store("tester", str(self.root.resolve()), "default", 1, 2, {"k": ["s1"]})
        self.assertEqual(got["k"].first_id, 4)

        # App-level shutdown guard prevents recreating seen_store after close.
        app, _ = self._make_app()
        self.assertIsNotNone(app._seen_store())
        app._seen_store_closed = True
        app.seen_store.close(wait=True)
        self.assertIsNone(app._seen_store())

    def test_gateway_provenance_and_initial_open_distinction(self) -> None:
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "unopened", "Unopened", activity=100)
            insert_message(db, "unopened", "assistant", "hello", msg_id=1, timestamp=100)
            insert_session(db, "opened", "Opened", activity=200)
            insert_message(db, "opened", "assistant", "v1", msg_id=2, timestamp=200)
            db.commit()

        # Initial open has no receipt -> unseen=False; previously opened + new reply -> unseen=True.
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "unopened").unseen)
        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="opened", row_ids=[2]))
        with closing(sqlite3.connect(self.default_db)) as db:
            insert_message(db, "opened", "assistant", "v2", msg_id=3, timestamp=210)
            db.commit()
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "opened").unseen)

        # Remote gateway / sidecar env vars must fail closed on ack_rendered_rows.
        for key in ("HERMES_TUI_GATEWAY_URL", "HERMES_TUI_SIDECAR_URL"):
            remote_env = dict(self.env, **{key: "http://127.0.0.1:9999"})
            self.assertFalse(ack_rendered_rows(remote_env, profile="default", session_id="opened", row_ids=[3]))

        # Mismatched rendered text proof (alone or mixed with valid older row) must fail closed.
        self.assertFalse(ack_rendered_rows(
            self.env,
            profile="default",
            session_id="opened",
            row_ids=[2, 3],
            row_proofs=[
                RenderedRowProof(row_id=2, role="assistant", text="v1"),
                RenderedRowProof(row_id=3, role="assistant", text="wrong text"),
            ],
        ))
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "opened").unseen)

        # Gateway provenance checks in App fail closed on missing/mismatched profile, missing session_id, or subagent_id.
        app, _ = self._make_app()
        app.launch_profile = "default"
        # Missing info.profile_name on resume -> no ack.
        app._on_session_resumed("opened", {
            "session_id": "live-open",
            "stored_session_id": "opened",
            "messages": [{"role": "assistant", "text": "v2", "row_id": 3}],
        })
        app._render()
        self.assertIsNone(app.last_seen_ack)
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "opened").unseen)

        # Missing session_id or subagent_id on gateway session.transcript -> no ack.
        ro_row = SessionRow("opened", "Opened", "", 100, 2, 210, resumable=False, profile="default")
        app._show_session_history(ro_row, {"rows": [{"role": "assistant", "text": "v2", "row_id": 3}]})
        app._render()
        self.assertIsNone(app.last_seen_ack)
        app._leave_pager()

        app._show_session_history(ro_row, {
            "session_id": "opened",
            "subagent_id": "child-1",
            "rows": [{"role": "assistant", "text": "v2", "row_id": 3}],
        })
        app._render()
        self.assertIsNone(app.last_seen_ack)
        app._leave_pager()

        # Cross-profile gateway row (row.profile != launch_profile) -> fails closed.
        other_profile_row = SessionRow("opened", "Opened", "", 100, 2, 210, resumable=False, profile="work")
        app._show_session_history(other_profile_row, {
            "session_id": "opened",
            "rows": [{"role": "assistant", "text": "v2", "row_id": 3}],
        })
        app._render()
        self.assertIsNone(app.last_seen_ack)
        app._leave_pager()
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "opened").unseen)

    def test_c1_seen_store_native_blob_rebuild_and_no_cross_match(self) -> None:
        db_path = seen_db_path(str(self.omh_home))
        assert db_path is not None
        db_path.parent.mkdir(parents=True, exist_ok=True)
        # Create an older TEXT-typed seen_receipts table and verify SessionSeenStore rebuilds it as BLOB.
        with closing(sqlite3.connect(db_path)) as legacy:
            legacy.executescript("""
                CREATE TABLE seen_receipts (
                    os_user TEXT NOT NULL,
                    authority_root TEXT NOT NULL,
                    profile TEXT NOT NULL,
                    store_dev INTEGER NOT NULL,
                    store_ino INTEGER NOT NULL,
                    conversation_id TEXT NOT NULL,
                    seen_row_id INTEGER NOT NULL,
                    seen_first_id INTEGER NOT NULL,
                    seen_message_uid TEXT NOT NULL,
                    seen_display_identity TEXT NOT NULL,
                    seen_at REAL NOT NULL,
                    PRIMARY KEY (os_user, authority_root, profile, store_dev, store_ino, conversation_id)
                ) WITHOUT ROWID;
                CREATE TABLE seen_aliases (
                    os_user TEXT NOT NULL,
                    authority_root TEXT NOT NULL,
                    profile TEXT NOT NULL,
                    store_dev INTEGER NOT NULL,
                    store_ino INTEGER NOT NULL,
                    alias_id TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    PRIMARY KEY (os_user, authority_root, profile, store_dev, store_ino, alias_id)
                ) WITHOUT ROWID;
            """)
            legacy.commit()

        store = SessionSeenStore(db_path)
        scope = SeenScope(
            os_user="tester",
            authority_root=str(self.root),
            profile="default",
            store_dev=1,
            store_ino=2,
        )
        blob_ident = b"\x00\x01\x02stock-blob-id"
        self.assertTrue(
            store.ack(
                scope,
                "s1",
                SeenWatermark(row_id=2, first_id=2, message_uid="u2", display_identity=blob_ident),
            )
        )
        with closing(sqlite3.connect(db_path)) as conn:
            col_type = {
                str(r[1]): str(r[2]).upper()
                for r in conn.execute("PRAGMA table_info(seen_receipts)").fetchall()
            }["seen_display_identity"]
            self.assertEqual(col_type, "BLOB")
            typeof_val = conn.execute(
                "SELECT typeof(seen_display_identity) FROM seen_receipts WHERE conversation_id = 's1'"
            ).fetchone()[0]
            self.assertEqual(typeof_val, "blob")

        # Strict TEXT vs BLOB non-cross-matching: same UTF-8 bytes as TEXT in messages must NOT match BLOB receipt.
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "Alpha")
            insert_message(db, "s1", "user", "hi", msg_id=1, timestamp=101, display_identity=b"same-id", message_uid="u1")
            insert_message(db, "s1", "assistant", "hello", msg_id=2, timestamp=102, display_identity=b"same-id-2", message_uid="u2")
            db.commit()
        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="s1", row_ids=[1, 2]))
        with closing(sqlite3.connect(self.default_db)) as db:
            db.execute("UPDATE messages SET display_identity = 'same-id-2' WHERE id = 2")
            insert_message(db, "s1", "assistant", "new", msg_id=3, timestamp=103)
            db.commit()
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

    def test_c2_tip_probe_past_64_hidden_rows_and_contiguous_prefix_barrier(self) -> None:
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "Deep")
            insert_message(db, "s1", "user", "q1", msg_id=1, timestamp=101)
            insert_message(db, "s1", "assistant", "a1", msg_id=2, timestamp=102)
            db.commit()

        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="s1", row_ids=[1, 2]))

        # Append >64 hidden / [System: / rewound / unknown-structured rows after id=2, then 1 visible reply before them?
        # Tip probe walks newest->oldest: put >64 ineligible rows at the tip ABOVE an eligible unseen row at id=3.
        with closing(sqlite3.connect(self.default_db)) as db:
            insert_message(db, "s1", "assistant", "visible unseen", msg_id=3, timestamp=103)
            for offset in range(4, 75):
                if offset % 3 == 0:
                    insert_message(db, "s1", "user", "[System: internal note]", msg_id=offset, timestamp=100 + offset)
                elif offset % 3 == 1:
                    insert_message(db, "s1", "assistant", "rewound", msg_id=offset, timestamp=100 + offset, active=0, compacted=0)
                else:
                    insert_message(
                        db,
                        "s1",
                        "assistant",
                        "\x00json:{\"type\": \"unknown_future_part\"}",
                        msg_id=offset,
                        timestamp=100 + offset,
                    )
            db.commit()

        inv = Inventory.read(self.env)
        self.assertTrue(self._row_for(inv, "default", "s1").unseen)

        # Omitting eligible row 3 must NOT ack row 75 (stops before unpainted eligible row 3).
        with closing(sqlite3.connect(self.default_db)) as db:
            insert_message(db, "s1", "assistant", "later visible", msg_id=75, timestamp=200)
            db.commit()
        self.assertFalse(ack_rendered_rows(self.env, profile="default", session_id="s1", row_ids=[75]))
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

        # Ineligible rows (4..74) are skipped rather than blocking: [3, 4, 75] acks up to 75 and clears unseen.
        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="s1", row_ids=[3, 4, 75]))
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

    def test_c3_skill_invocation_steer_and_unknown_projection_symmetry(self) -> None:
        skill_content = (
            '[IMPORTANT: The user has invoked the "commit" skill. '
            'The full skill content is loaded below.]\n'
            'The user has provided the following instruction alongside the skill invocation: fix bug\n\n'
            '[Runtime note: done]'
        )
        steer_content = (
            '[OUT-OF-BAND USER MESSAGE — a direct message from the user, delivered '
            'once at this position; not tool output and not a new delivery when replayed from conversation history]\n'
            'focus on tests\n'
            '[/OUT-OF-BAND USER MESSAGE]'
        )
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "Projections")
            m1 = insert_message(db, "s1", "user", skill_content, msg_id=1, timestamp=101)
            m2 = insert_message(db, "s1", "user", steer_content, msg_id=2, timestamp=102, display_kind="steer")
            m3 = insert_message(db, "s1", "assistant", "\x00json:{bad json", msg_id=3, timestamp=103)
            db.commit()

        inv = Inventory.read(self.env)
        handle = self._row_for(inv, "default", "s1").local
        transcript = inv.transcript(self.env, handle)
        self.assertEqual([r["row_id"] for r in transcript["rows"]], [m1, m2])
        self.assertEqual(transcript["rows"][0]["text"], "/commit fix bug")
        self.assertEqual(transcript["rows"][0]["display_kind"], "skill_invocation")
        self.assertEqual(transcript["rows"][1]["text"], "focus on tests")

        # Unknown/corrupt structured row m3 is not ackable.
        self.assertFalse(ack_rendered_rows(self.env, profile="default", session_id="s1", row_ids=[m3]))
        # Eligible rows m1, m2 are ackable with their projected rendered proofs.
        self.assertTrue(
            ack_rendered_rows(
                self.env,
                profile="default",
                session_id="s1",
                row_ids=[m1, m2],
                row_proofs=[
                    RenderedRowProof(row_id=m1, role="user", text="/commit fix bug", display_kind="skill_invocation"),
                    RenderedRowProof(row_id=m2, role="user", text="focus on tests", display_kind="steer"),
                ],
            )
        )

    def test_c4_proof_gap_blocks_tail_and_skips_ineligible_rows(self) -> None:
        # 1. Exact proof-based red probe: receipt at 1, eligible 2 and 3, submit only proof for 3 -> rejected.
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "GapProbe")
            insert_message(db, "s1", "user", "q1", msg_id=1, timestamp=101)
            db.commit()
        self.assertTrue(
            ack_rendered_rows(
                self.env,
                profile="default",
                session_id="s1",
                row_ids=[1],
                row_proofs=[RenderedRowProof(row_id=1, role="user", text="q1")],
            )
        )
        with closing(sqlite3.connect(self.default_db)) as db:
            insert_message(db, "s1", "assistant", "a1", msg_id=2, timestamp=102)
            insert_message(db, "s1", "user", "q2", msg_id=3, timestamp=103)
            db.commit()
        self.assertFalse(
            ack_rendered_rows(
                self.env,
                profile="default",
                session_id="s1",
                row_ids=[3],
                row_proofs=[RenderedRowProof(row_id=3, role="user", text="q2")],
            )
        )
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

        # 2. Valid earlier prefix (2) then unpainted gap (3) and rendered tail (4) -> advances only to 2.
        with closing(sqlite3.connect(self.default_db)) as db:
            insert_message(db, "s1", "assistant", "a2", msg_id=4, timestamp=104)
            db.commit()
        self.assertTrue(
            ack_rendered_rows(
                self.env,
                profile="default",
                session_id="s1",
                row_ids=[2, 4],
                row_proofs=[
                    RenderedRowProof(row_id=2, role="assistant", text="a1"),
                    RenderedRowProof(row_id=4, role="assistant", text="a2"),
                ],
            )
        )
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s1").unseen)
        # Proving 3 and 4 now clears unseen.
        self.assertTrue(
            ack_rendered_rows(
                self.env,
                profile="default",
                session_id="s1",
                row_ids=[3, 4],
                row_proofs=[
                    RenderedRowProof(row_id=3, role="user", text="q2"),
                    RenderedRowProof(row_id=4, role="assistant", text="a2"),
                ],
            )
        )
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

    def test_c5_visible_ineligible_visible_sequence_clears_when_eligible_proved(self) -> None:
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s1", "IneligibleMiddle")
            insert_message(db, "s1", "user", "q1", msg_id=1, timestamp=101)
            db.commit()
        self.assertTrue(
            ack_rendered_rows(
                self.env,
                profile="default",
                session_id="s1",
                row_ids=[1],
                row_proofs=[RenderedRowProof(row_id=1, role="user", text="q1")],
            )
        )
        with closing(sqlite3.connect(self.default_db)) as db:
            insert_message(db, "s1", "assistant", "visible one", msg_id=2, timestamp=102)
            insert_message(db, "s1", "user", "[System: hidden note]", msg_id=3, timestamp=103)
            insert_message(db, "s1", "assistant", "", msg_id=4, timestamp=104, display_kind="hidden")
            insert_message(db, "s1", "assistant", "visible two", msg_id=5, timestamp=105)
            db.commit()

        self.assertTrue(
            ack_rendered_rows(
                self.env,
                profile="default",
                session_id="s1",
                row_ids=[2, 5],
                row_proofs=[
                    RenderedRowProof(row_id=2, role="assistant", text="visible one"),
                    RenderedRowProof(row_id=5, role="assistant", text="visible two"),
                ],
            )
        )
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s1").unseen)

    def test_c1_waiting_user_block_stays_in_live_block_ids_and_eviction_clears_painted_ids(self) -> None:
        transcript = Transcript()
        waiting = transcript.add_user("pending prompt", waiting=True)
        transcript.take_stable_lines(80, DEFAULT_THEME)
        self.assertIn(id(waiting), transcript.live_block_ids())
        self.assertNotIn(id(waiting), transcript.painted_block_ids)

        transcript.stop_waiting(waiting)
        transcript.take_stable_lines(80, DEFAULT_THEME)
        self.assertNotIn(id(waiting), transcript.live_block_ids())
        self.assertIn(id(waiting), transcript.painted_block_ids)

        for idx in range(BLOCK_CAP + 5):
            transcript.add_user(f"msg-{idx}")
        transcript.take_stable_lines(80, DEFAULT_THEME)
        self.assertEqual(len(transcript.blocks), BLOCK_CAP)
        self.assertNotIn(id(waiting), transcript.painted_block_ids)

    def test_c2_odd_home_paths_and_idle_read_creates_no_sidecars(self) -> None:
        odd_names = ("a#b", "50%41") if os.name == "nt" else ("a#b", "a?b", "50%41")
        with TemporaryDirectory(dir=Path.cwd(), prefix=".test-odd-home-") as temp_dir:
            base = Path(temp_dir)
            decoy_dir = base / "50A"
            decoy_dir.mkdir(parents=True, exist_ok=True)
            for name in odd_names:
                hermes_home = base / name / ".hermes"
                omh_home = base / name / ".omh"
                state_db = hermes_home / "state.db"
                with closing(create_stock_store(state_db)) as db:
                    insert_session(db, "s1", f"Odd-{name}")
                    insert_message(db, "s1", "assistant", "hello", msg_id=1, timestamp=101)
                    db.commit()
                odd_env = {
                    "HERMES_HOME": str(hermes_home),
                    "OMH_HOME": str(omh_home),
                    "USER": "tester",
                }
                self.assertTrue(
                    ack_rendered_rows(
                        odd_env,
                        profile="default",
                        session_id="s1",
                        row_ids=[1],
                        row_proofs=[RenderedRowProof(row_id=1, role="assistant", text="hello")],
                    )
                )
                seen_db = seen_db_path(omh_home)
                assert seen_db is not None
                self.assertTrue(seen_db.exists())
                self.assertEqual(list(decoy_dir.iterdir()), [])
                self.assertFalse((base / "a").exists())
                for suffix in ("-wal", "-shm", "-journal"):
                    self.assertFalse(seen_db.with_name(seen_db.name + suffix).exists())
                    self.assertFalse(state_db.with_name(state_db.name + suffix).exists())

                inv = Inventory.read(odd_env)
                self.assertFalse(self._row_for(inv, "default", "s1").unseen)
                for suffix in ("-wal", "-shm", "-journal"):
                    self.assertFalse(seen_db.with_name(seen_db.name + suffix).exists())
                    self.assertFalse(state_db.with_name(state_db.name + suffix).exists())

    def test_c3_128bit_store_dev_ino_negative_dev_zero_and_oversized_watermark(self) -> None:
        seen_db = seen_db_path(self.omh_home)
        assert seen_db is not None
        store = SessionSeenStore(seen_db)
        try:
            ino_a = (1 << 127) + 1
            ino_b = (1 << 127) + 2
            wm1 = SeenWatermark(row_id=1, first_id=1, message_uid="u1", display_identity=b"id1")
            wm2 = SeenWatermark(row_id=2, first_id=2, message_uid="u2", display_identity=b"id2")

            self.assertTrue(store.ack(SeenScope("tester", "/auth", "default", -1, ino_a), "s1", wm1, lineage=("alias1",)))
            self.assertTrue(store.ack(SeenScope("tester", "/auth", "default", -1, ino_b), "s1", wm2, lineage=("alias1",)))
            self.assertTrue(store.ack(SeenScope("tester", "/auth", "default", 1 << 63, 1 << 64), "s2", wm1))
            self.assertTrue(store.ack(SeenScope("tester", "/auth", "default", 0, 0), "s3", wm1))

            got_a = store.read_receipts_for_store("tester", "/auth", "default", -1, ino_a, {"k": ["alias1"]})
            got_b = store.read_receipts_for_store("tester", "/auth", "default", -1, ino_b, {"k": ["alias1"]})
            got_64 = store.read_receipts_for_store("tester", "/auth", "default", 1 << 63, 1 << 64, {"k": ["s2"]})
            got_zero = store.read_receipts_for_store("tester", "/auth", "default", 0, 0, {"k": ["s3"]})

            self.assertEqual(got_a["k"].first_id, 1)
            self.assertEqual(got_a["k"].store_dev, -1)
            self.assertEqual(got_a["k"].store_ino, ino_a)
            self.assertEqual(got_b["k"].first_id, 2)
            self.assertEqual(got_b["k"].store_ino, ino_b)
            self.assertEqual(got_64["k"].store_dev, 1 << 63)
            self.assertEqual(got_64["k"].store_ino, 1 << 64)
            self.assertEqual(got_zero["k"].store_dev, 0)
            self.assertEqual(got_zero["k"].store_ino, 0)

            # Oversized row_id / first_id and negative store_ino must fail closed.
            self.assertFalse(
                store.ack(
                    SeenScope("tester", "/auth", "default", 1, 2),
                    "s4",
                    SeenWatermark(row_id=1 << 63, first_id=1, message_uid="u4", display_identity=b"id4"),
                )
            )
            self.assertFalse(
                store.ack(
                    SeenScope("tester", "/auth", "default", 1, 2),
                    "s4",
                    SeenWatermark(row_id=1, first_id=1 << 63, message_uid="u4", display_identity=b"id4"),
                )
            )
            self.assertFalse(store.ack(SeenScope("tester", "/auth", "default", 1, -1), "s4", wm1))
            self.assertEqual(store.read_receipts_for_store("tester", "/auth", "default", 1, -1, {"k": ["s4"]}), {})
        finally:
            store.close(wait=True)

        # End-to-end Inventory.read + ack_rendered_rows with mocked 128-bit Windows lstat.
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s-win", "Windows128")
            insert_message(db, "s-win", "assistant", "hi", msg_id=1, timestamp=101)
            db.commit()

        real_lstat = Path.lstat

        def fake_lstat(path_self: Path):
            st = real_lstat(path_self)
            if path_self == self.default_db:
                return os.stat_result((
                    st.st_mode,
                    (1 << 127) + 1,
                    -7,
                    st.st_nlink,
                    st.st_uid,
                    st.st_gid,
                    st.st_size,
                    st.st_atime,
                    st.st_mtime,
                    st.st_ctime,
                ))
            return st

        with mock.patch.object(Path, "lstat", fake_lstat):
            self.assertTrue(
                ack_rendered_rows(
                    self.env,
                    profile="default",
                    session_id="s-win",
                    row_ids=[1],
                    row_proofs=[RenderedRowProof(row_id=1, role="assistant", text="hi")],
                )
            )
            self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s-win").unseen)

    def test_c4_atomic_schema_rebuild_db_deletion_and_run_ack_error_isolation(self) -> None:
        seen_db = seen_db_path(self.omh_home)
        assert seen_db is not None
        seen_db.parent.mkdir(parents=True, exist_ok=True)
        wm = SeenWatermark(row_id=1, first_id=1, message_uid="u1", display_identity=b"id1")
        ino_128 = (1 << 127) + 1
        scope = SeenScope("tester", "/auth", "default", 1, ino_128)

        # 1. Legacy INTEGER schema on both tables -> read fails closed, ack atomically rebuilds to TEXT.
        with closing(sqlite3.connect(seen_db)) as raw:
            raw.executescript(
                """
                CREATE TABLE seen_receipts (
                    os_user TEXT NOT NULL, authority_root TEXT NOT NULL, profile TEXT NOT NULL,
                    store_dev INTEGER NOT NULL, store_ino INTEGER NOT NULL, conversation_id TEXT NOT NULL,
                    seen_row_id INTEGER NOT NULL, seen_first_id INTEGER NOT NULL, seen_message_uid TEXT NOT NULL,
                    seen_display_identity BLOB NOT NULL, seen_at REAL NOT NULL,
                    PRIMARY KEY (os_user, authority_root, profile, store_dev, store_ino, conversation_id)
                ) WITHOUT ROWID;
                CREATE TABLE seen_aliases (
                    os_user TEXT NOT NULL, authority_root TEXT NOT NULL, profile TEXT NOT NULL,
                    store_dev INTEGER NOT NULL, store_ino INTEGER NOT NULL, alias_id TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    PRIMARY KEY (os_user, authority_root, profile, store_dev, store_ino, alias_id)
                ) WITHOUT ROWID;
                """
            )

        store = SessionSeenStore(seen_db)
        try:
            self.assertEqual(store.read_receipts_for_store("tester", "/auth", "default", 1, ino_128, {"k": ["s1"]}), {})
            self.assertTrue(store.ack(scope, "s1", wm, lineage=("a1",)))
            self.assertEqual(store.read_receipts_for_store("tester", "/auth", "default", 1, ino_128, {"k": ["a1"]})["k"].first_id, 1)

            # 2. Half-migrated DB (seen_receipts TEXT, seen_aliases INTEGER) -> read fails closed, ack rebuilds both.
            with closing(sqlite3.connect(seen_db)) as raw:
                raw.execute("DROP TABLE seen_aliases")
                raw.execute(
                    """
                    CREATE TABLE seen_aliases (
                        os_user TEXT NOT NULL, authority_root TEXT NOT NULL, profile TEXT NOT NULL,
                        store_dev INTEGER NOT NULL, store_ino INTEGER NOT NULL, alias_id TEXT NOT NULL,
                        conversation_id TEXT NOT NULL,
                        PRIMARY KEY (os_user, authority_root, profile, store_dev, store_ino, alias_id)
                    ) WITHOUT ROWID
                    """
                )
                raw.commit()
            self.assertEqual(store.read_receipts_for_store("tester", "/auth", "default", 1, ino_128, {"k": ["a1"]}), {})
            self.assertTrue(store.ack(scope, "s1", wm, lineage=("a1",)))
            with closing(sqlite3.connect(seen_db)) as raw:
                alias_types = {r[1]: str(r[2]).upper() for r in raw.execute("PRAGMA table_info(seen_aliases)")}
            self.assertEqual(alias_types["store_dev"], "TEXT")
            self.assertEqual(alias_types["store_ino"], "TEXT")

            # 3. Deleting tui_session_seen.db under a live store recovers cleanly on next ack.
            seen_db.unlink()
            self.assertTrue(store.ack(scope, "s2", wm, lineage=("a2",)))
            self.assertEqual(store.read_receipts_for_store("tester", "/auth", "default", 1, ino_128, {"k": ["a2"]})["k"].first_id, 1)
        finally:
            store.close(wait=True)

        # 4. sqlite3.OperationalError inside App._ack_rendered_rows._run_ack returns False, never raises.
        app, _ = self._make_app()
        try:
            with mock.patch("omh.tui.profile_sessions._store", side_effect=sqlite3.OperationalError("database is locked")):
                future = app._ack_rendered_rows(
                    profile="default",
                    session_id="s1",
                    row_ids=[1],
                    row_proofs=[RenderedRowProof(row_id=1, role="assistant", text="hi")],
                    requested_session_id="req-other",
                )
                assert future is not None
                self.assertFalse(future.result(timeout=5.0))
        finally:
            app.seen_store.close(wait=True)

    def test_carry_tool_calling_live_turns_with_and_without_commentary_ack_cleanly(self) -> None:
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s-tools", "Tool Turn", activity=200)
            insert_message(db, "s-tools", "user", "initial", msg_id=1, timestamp=101)
            insert_message(db, "s-tools", "assistant", "ready", msg_id=2, timestamp=102)
            db.commit()
        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="s-tools", row_ids=[1, 2]))

        # Turn 1: tool call without commentary -> 4 rows [user=3, empty-assistant=4, tool=5, final=6]
        with closing(sqlite3.connect(self.default_db)) as db:
            insert_message(db, "s-tools", "user", "check files", msg_id=3, timestamp=103)
            insert_message(db, "s-tools", "assistant", "", msg_id=4, timestamp=104)
            insert_message(db, "s-tools", "tool", "file1.py", msg_id=5, timestamp=105)
            insert_message(db, "s-tools", "assistant", "Found file1.py", msg_id=6, timestamp=106)
            db.commit()
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s-tools").unseen)

        app, _ = self._make_app()
        app.launch_profile = "default"
        app.stored_id = "s-tools"
        app.transcript.add_user("check files")
        app._on_event(Event("message.start", app.sid, {}))
        app._render()
        app._on_event(Event("message.delta", app.sid, {"text": "Found file1.py"}))
        app._on_event(Event("message.complete", app.sid, {
            "text": "Found file1.py",
            "status": "complete",
            "persisted_turn": {"row_ids": [3, 4, 5, 6], "final_assistant_row_id": 6, "complete": True},
        }))
        app._render()
        self.assertIsNotNone(app.last_seen_ack)
        self.assertTrue(app.last_seen_ack.result(5))
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s-tools").unseen)

        # Turn 2: tool call WITH intermediate commentary -> [user=7, commentary=8, tool=9, final=10]
        with closing(sqlite3.connect(self.default_db)) as db:
            insert_message(db, "s-tools", "user", "run tests", msg_id=7, timestamp=107)
            insert_message(db, "s-tools", "assistant", "Running pytest now", msg_id=8, timestamp=108)
            insert_message(db, "s-tools", "tool", "10 passed", msg_id=9, timestamp=109)
            insert_message(db, "s-tools", "assistant", "All 10 tests pass", msg_id=10, timestamp=110)
            db.commit()
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s-tools").unseen)

        app.transcript.add_user("run tests")
        app._on_event(Event("message.start", app.sid, {}))
        app._on_event(Event("message.interim", app.sid, {"text": "Running pytest now"}))
        app._render()
        app._on_event(Event("message.delta", app.sid, {"text": "All 10 tests pass"}))
        app._on_event(Event("message.complete", app.sid, {
            "text": "All 10 tests pass",
            "status": "complete",
            "persisted_turn": {"row_ids": [7, 8, 9, 10], "final_assistant_row_id": 10, "complete": True},
        }))
        app._render()
        self.assertTrue(app.last_seen_ack.result(5))
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s-tools").unseen)

    def test_carry_compacted_and_rotated_sessions_first_open_ack_without_gap(self) -> None:
        # 1) In-place compaction: rows 1,2 compacted (active=0, compacted=1); active rows are 4,5.
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s-cmp", "Compacted", activity=300)
            insert_message(db, "s-cmp", "user", "old q", msg_id=1, timestamp=101, active=0, compacted=1, display_identity="c1")
            insert_message(db, "s-cmp", "assistant", "old a", msg_id=2, timestamp=102, active=0, compacted=1, display_identity="c2")
            insert_message(db, "s-cmp", "assistant", "old a", msg_id=4, timestamp=104, active=1, compacted=0, display_identity="c2")
            insert_message(db, "s-cmp", "assistant", "fresh", msg_id=5, timestamp=105, active=1, compacted=0, display_identity="c5")
            # 2) Compression-rotated child s-rot-2 whose parent s-rot-1 kept active=1 rows 10,11.
            insert_session(db, "s-rot-1", "Rotated", activity=200)
            db.execute("UPDATE sessions SET end_reason = 'compression', ended_at = 250 WHERE id = 's-rot-1'")
            insert_message(db, "s-rot-1", "user", "p-q", msg_id=10, timestamp=200, active=1, display_identity="r10")
            insert_message(db, "s-rot-1", "assistant", "p-a", msg_id=11, timestamp=201, active=1, display_identity="r11")
            insert_session(db, "s-rot-2", "Rotated", activity=350, parent="s-rot-1")
            insert_message(db, "s-rot-2", "assistant", "p-a", msg_id=12, timestamp=202, active=1, display_identity="r11")
            insert_message(db, "s-rot-2", "assistant", "child reply", msg_id=13, timestamp=203, active=1, display_identity="r13")
            db.commit()

        # First open of compacted s-cmp only receives active rows [4, 5].
        self.assertTrue(ack_rendered_rows(
            self.env,
            profile="default",
            session_id="s-cmp",
            row_ids=[4, 5],
            row_proofs=[
                RenderedRowProof(row_id=4, role="assistant", text="old a"),
                RenderedRowProof(row_id=5, role="assistant", text="fresh"),
            ],
        ))
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s-cmp").unseen)

        # First open of rotated child s-rot-2 only receives child rows [12, 13].
        self.assertTrue(ack_rendered_rows(
            self.env,
            profile="default",
            session_id="s-rot-2",
            row_ids=[12, 13],
            row_proofs=[
                RenderedRowProof(row_id=12, role="assistant", text="p-a"),
                RenderedRowProof(row_id=13, role="assistant", text="child reply"),
            ],
        ))
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s-rot-2").unseen)

    def test_carry_long_resumed_session_and_interrupt_sentinel_and_highlight_and_conn_close(self) -> None:
        from omh.tui.session_seen_store import _connect_ro, _connect_rw
        from omh.tui.transcript import INTERRUPT_SENTINEL_FIXED, INTERRUPT_SENTINEL_TAIL

        sentinel = f"{INTERRUPT_SENTINEL_FIXED}12.5{INTERRUPT_SENTINEL_TAIL}"
        with closing(create_stock_store(self.default_db)) as db:
            insert_session(db, "s-long", "Long Chat", activity=900)
            for idx in range(1, 141):
                role = "user" if idx % 2 else "assistant"
                insert_message(db, "s-long", role, f"line-{idx}\nextra-{idx}", msg_id=idx, timestamp=100 + idx)
            insert_session(db, "s-sent", "Sentinel", activity=400)
            insert_message(db, "s-sent", "user", "hello", msg_id=201, timestamp=301)
            insert_message(db, "s-sent", "assistant", sentinel, msg_id=202, timestamp=302)
            insert_message(db, "s-sent", "assistant", "real reply", msg_id=203, timestamp=303)
            db.commit()

        # Baseline receipt on s-long at row 1, then resume all 140 messages (exceeds REDRAW_TAIL_ROWS).
        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="s-long", row_ids=[1]))
        self.assertTrue(self._row_for(Inventory.read(self.env), "default", "s-long").unseen)

        app, _ = self._make_app()
        # Verify lazy session.create (launch_profile == "") adopts profile_name on resume.
        app.launch_profile = ""
        long_msgs = [
            {"role": "user" if idx % 2 else "assistant", "text": f"line-{idx}\nextra-{idx}", "row_id": idx}
            for idx in range(1, 141)
        ]
        app._on_session_resumed("s-long", {
            "session_id": "live-long",
            "stored_session_id": "s-long",
            "messages": long_msgs,
            "info": {"profile_name": "default"},
        })
        self.assertEqual(app.launch_profile, "default")
        app._render()
        self.assertIsNotNone(app.last_seen_ack)
        self.assertTrue(app.last_seen_ack.result(5))
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s-long").unseen)

        # Interrupt sentinel does not trigger unseen or misbind proofs on resume.
        self.assertTrue(ack_rendered_rows(self.env, profile="default", session_id="s-sent", row_ids=[201]))
        # Sentinel alone is ineligible; only 203 makes it unseen, and resuming [201, 202(sentinel), 203] clears it.
        app._on_session_resumed("s-sent", {
            "session_id": "live-sent",
            "stored_session_id": "s-sent",
            "messages": [
                {"role": "user", "text": "hello", "row_id": 201},
                {"role": "assistant", "text": sentinel, "row_id": 202},
                {"role": "assistant", "text": "real reply", "row_id": 203},
            ],
            "info": {"profile_name": "default"},
        })
        app._render()
        self.assertTrue(app.last_seen_ack.result(5))
        self.assertFalse(self._row_for(Inventory.read(self.env), "default", "s-sent").unseen)

        # Highlighted New badge preserves theme.ok.fg so it stays distinct from the highlighted title.
        r1 = SessionRow("s1", "Selected Unseen", "", 100, 1, 300, profile="default", unseen=True)
        picker = SessionPicker([r1], current="other", profiles=("default",))
        lines = picker.lines(80, DEFAULT_THEME, 10, 400)
        selected_line = next(line for line in lines if "Selected Unseen" in line_text(line))
        badge_span = next(span for span in selected_line if "New" in span.text)
        self.assertEqual(badge_span.style.fg, DEFAULT_THEME.ok.fg)
        self.assertTrue(badge_span.style.bold)

        # Connection leak guard: PRAGMA failure closes the underlying sqlite3 connection.
        class _FailPragmaConn:
            def __init__(self) -> None:
                self.closed = False
                self.isolation_level = None

            def execute(self, _sql: str) -> None:
                raise sqlite3.OperationalError("pragma failed")

            def close(self) -> None:
                self.closed = True

        fake_rw = _FailPragmaConn()
        with mock.patch("omh.tui.session_seen_store.sqlite3.connect", return_value=fake_rw):
            with self.assertRaises(sqlite3.OperationalError):
                _connect_rw(self.omh_home / "tui" / "session_seen.db")
        self.assertTrue(fake_rw.closed)

        fake_ro = _FailPragmaConn()
        with mock.patch("omh.tui.session_seen_store.sqlite_readonly.connect_readonly", return_value=fake_ro):
            with self.assertRaises(sqlite3.OperationalError):
                _connect_ro(self.omh_home / "tui" / "session_seen.db")
        self.assertTrue(fake_ro.closed)
