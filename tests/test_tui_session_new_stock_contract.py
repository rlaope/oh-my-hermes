"""Stock Hermes f46aa83e73d30eda6dadecb5283882a78cceb11b contract tests (red-first).

Pins the exact unmodified stock Hermes contracts:
1. SQLite DDL (`messages.display_identity BLOB`, `active`, `compacted`, `_compressed_summary`, etc.)
2. `display_identity` writer: 32-byte SHA-256 digest of `repr(key)` (`bytes`, SQLite `BLOB`)
3. Projection / hidden rules (`[System:` user markers, `display_kind='hidden'`, `model_only`,
   `active=0, compacted=0` removed/rewound rows, `\x00json:` multimodal JSON)
4. Exact live-captured stdio `session.resume` payloads for default profile, named profile (`work`),
   and rotated session (`sess-rot-parent` -> `sess-rot-child`), all WITHOUT `stored_session_id`
5. Critic hazards: >64 tip-probe starvation via model_only/`[System:` rows, rewind vs compaction
   `MIN(id)` symmetry, and offscreen/store-mutation ack races.
"""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from typing import Any
import unittest
import uuid

from test_tui_modes import make_app

from omh.tui.profile_sessions import Inventory, RenderedRowProof, ack_rendered_rows
from omh.tui.session_seen_store import (
    SeenScope,
    SeenWatermark,
    SessionSeenStore,
    authority_root_for_environ,
    current_os_user,
    seen_db_path,
)

_CONTENT_JSON_PREFIX = "\x00json:"

# Exact stock Hermes f46aa83e73d30eda6dadecb5283882a78cceb11b DDL (core tables & indexes).
STOCK_DDL_SQL = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    user_id TEXT,
    profile_name TEXT,
    created_source TEXT,
    chat_id TEXT,
    model TEXT,
    model_config TEXT,
    system_prompt TEXT,
    system_prompt_hash TEXT,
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
    cost_source TEXT,
    title TEXT,
    last_activity_at REAL,
    rewind_count INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0,
    auto_archived INTEGER NOT NULL DEFAULT 0,
    pinned INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0,
    last_read_at REAL,
    tool_names TEXT,
    transcript_revision INTEGER NOT NULL DEFAULT 0,
    prompt_cache_clock TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id),
    role TEXT NOT NULL,
    content TEXT,
    tool_call_id TEXT,
    tool_calls TEXT,
    tool_name TEXT,
    effect_disposition TEXT,
    timestamp REAL NOT NULL,
    token_count INTEGER,
    finish_reason TEXT,
    reasoning TEXT,
    reasoning_content TEXT,
    reasoning_details TEXT,
    codex_reasoning_items TEXT,
    codex_message_items TEXT,
    platform_message_id TEXT,
    observed INTEGER DEFAULT 0,
    _compressed_summary INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    compacted INTEGER NOT NULL DEFAULT 0,
    api_content TEXT,
    display_kind TEXT,
    display_metadata TEXT,
    display_identity BLOB,
    display_order INTEGER,
    message_uid TEXT,
    absorbed_message_uids TEXT,
    tool_call_uids TEXT,
    tool_call_uid TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_parent ON sessions(parent_session_id);
CREATE INDEX IF NOT EXISTS idx_messages_session_id ON messages(session_id, id);
CREATE INDEX IF NOT EXISTS idx_messages_session_active ON messages(session_id, active, timestamp);
CREATE INDEX IF NOT EXISTS idx_messages_display_identity ON messages(session_id, display_identity, display_order);
CREATE TABLE IF NOT EXISTS state_meta (key TEXT PRIMARY KEY, value TEXT);
"""

# Exact live-captured stdio `session.resume` payloads from unmodified stock Hermes f46aa83e73d30eda6dadecb5283882a78cceb11b.
STOCK_STDIO_RESUME_DEFAULT: dict[str, Any] = {
    "session_id": "7a99208a",
    "resumed": "sess-default-1",
    "message_count": 2,
    "messages": [
        {"role": "user", "text": "Hello default", "timestamp": 1000.0, "row_id": 1},
        {"role": "assistant", "text": "Hi from default", "timestamp": 1001.0, "row_id": 2},
    ],
    "messages_omitted": False,
    "info": {
        "cwd": "/tmp/hermes_root/",
        "branch": "",
        "project": None,
        "model": "test-model",
        "tools": {},
        "skills": {},
        "lazy": True,
        "desktop_contract": 8,
        "profile_name": "default",
    },
    "inflight": None,
    "running": False,
    "session_key": "sess-default-1",
    "started_at": 1796343278.9439921,
    "status": "idle",
}

STOCK_STDIO_RESUME_NAMED_WORK: dict[str, Any] = {
    "session_id": "1b0524de",
    "resumed": "sess-work-1",
    "message_count": 2,
    "messages": [
        {"role": "user", "text": "Hello work", "timestamp": 3000.0, "row_id": 1},
        {"role": "assistant", "text": "Hi from work", "timestamp": 3001.0, "row_id": 2},
    ],
    "messages_omitted": False,
    "info": {
        "cwd": "/tmp/hermes_root/profiles/work",
        "branch": "",
        "project": None,
        "model": "test-model",
        "tools": {},
        "skills": {},
        "lazy": True,
        "desktop_contract": 8,
        "profile_name": "work",
    },
    "inflight": None,
    "running": False,
    "session_key": "sess-work-1",
    "started_at": 1796343279.116698,
    "status": "idle",
}

STOCK_STDIO_RESUME_ROTATED_FROM_PARENT: dict[str, Any] = {
    "session_id": "0664f778",
    "resumed": "sess-rot-child",
    "message_count": 5,
    "messages": [
        {"role": "user", "text": "Parent user msg", "timestamp": 2000.0, "row_id": 4},
        {"role": "assistant", "text": "Parent reply", "timestamp": 2001.0, "row_id": 5},
        {"role": "user", "text": "[CONTEXT COMPACTION]\nSummary", "timestamp": 2002.0, "row_id": 6},
        {"role": "user", "text": "Child follow-up", "timestamp": 2003.0, "row_id": 7},
        {"role": "assistant", "text": "Child reply", "timestamp": 2004.0, "row_id": 8},
    ],
    "messages_omitted": False,
    "info": {
        "cwd": "/tmp/hermes_root/",
        "branch": "",
        "project": None,
        "model": "test-model",
        "tools": {},
        "skills": {},
        "lazy": True,
        "desktop_contract": 8,
        "profile_name": "default",
    },
    "inflight": None,
    "running": False,
    "session_key": "sess-rot-child",
    "started_at": 1796343279.166056,
    "status": "idle",
}


def stock_encode_content(content: Any) -> Any:
    if isinstance(content, str):
        if not content.startswith(_CONTENT_JSON_PREFIX):
            return content
    elif content is None or isinstance(content, (bytes, int, float)):
        return content
    return _CONTENT_JSON_PREFIX + json.dumps(content)


def stock_display_identity(
    role: str,
    encoded_content: Any,
    timestamp: float,
    *,
    tool_call_id: str | None = None,
    tool_calls: str | None = None,
    tool_name: str | None = None,
) -> bytes:
    key = (role, encoded_content, timestamp, tool_call_id, tool_calls, tool_name)
    return hashlib.sha256(repr(key).encode("utf-8", "surrogatepass")).digest()


def create_stock_db(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript(STOCK_DDL_SQL)
    return db


def stock_create_session(
    db: sqlite3.Connection,
    session_id: str,
    *,
    source: str = "tui",
    profile_name: str = "default",
    title: str | None = None,
    parent_session_id: str | None = None,
    started_at: float = 1000.0,
    end_reason: str | None = None,
) -> None:
    db.execute(
        """
        INSERT INTO sessions (id, source, profile_name, title, parent_session_id, started_at, last_activity_at, end_reason, message_count)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
        """,
        (session_id, source, profile_name, title, parent_session_id, started_at, started_at, end_reason),
    )
    db.commit()


def stock_append_message(
    db: sqlite3.Connection,
    session_id: str,
    *,
    role: str,
    content: Any,
    timestamp: float,
    active: int = 1,
    compacted: int = 0,
    compressed_summary: int = 0,
    display_kind: str | None = None,
    display_metadata: dict[str, Any] | None = None,
    display_identity: bytes | None = None,
    message_uid: str | None = None,
    tool_call_id: str | None = None,
    tool_name: str | None = None,
) -> tuple[int, bytes, str]:
    encoded = stock_encode_content(content)
    di = display_identity if display_identity is not None else stock_display_identity(
        role, encoded, timestamp, tool_call_id=tool_call_id, tool_name=tool_name
    )
    uid = message_uid or uuid.uuid4().hex
    meta_json = json.dumps(display_metadata) if display_metadata else None
    cur = db.execute(
        """
        INSERT INTO messages (
            session_id, role, content, tool_call_id, tool_name, timestamp,
            _compressed_summary, active, compacted, display_kind, display_metadata,
            display_identity, message_uid
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            session_id, role, encoded, tool_call_id, tool_name, timestamp,
            compressed_summary, active, compacted, display_kind, meta_json,
            sqlite3.Binary(di), uid,
        ),
    )
    assert cur.lastrowid is not None
    msg_id = int(cur.lastrowid)
    db.execute(
        "UPDATE sessions SET message_count = message_count + 1, last_activity_at = MAX(COALESCE(last_activity_at, 0), ?) WHERE id = ?",
        (timestamp, session_id),
    )
    db.commit()
    return msg_id, di, uid


def make_stock_env(tmp: Path, *, active_profile: str = "default") -> dict[str, str]:
    hermes_root = tmp / "hermes_root"
    hermes_root.mkdir(parents=True, exist_ok=True)
    omh_home = tmp / "omh_home"
    omh_home.mkdir(parents=True, exist_ok=True)
    work_home = hermes_root / "profiles" / "work"
    work_home.mkdir(parents=True, exist_ok=True)
    (work_home / ".profile").write_text("work\n")

    active_home = hermes_root if active_profile == "default" else hermes_root / "profiles" / active_profile
    return {
        "USER": "tester",
        "HERMES_HOME": str(active_home),
        "OMH_HOME": str(omh_home),
    }


class StockContractRedTests(unittest.TestCase):
    def test_f1_ack_rendered_rows_accepts_stock_blob_display_identity(self) -> None:
        with TemporaryDirectory() as td:
            tmp = Path(td)
            env = make_stock_env(tmp, active_profile="default")
            db_path = Path(env["HERMES_HOME"]) / "state.db"
            with closing(create_stock_db(db_path)) as db:
                stock_create_session(db, "sess-default-1", title="Default Chat")
                id1, di1, _ = stock_append_message(db, "sess-default-1", role="user", content="Hello default", timestamp=1000.0)
                id2, di2, _ = stock_append_message(db, "sess-default-1", role="assistant", content="Hi from default", timestamp=1001.0)
                self.assertIsInstance(di1, bytes)
                self.assertEqual(len(di2), 32)

            acked = ack_rendered_rows(
                env,
                profile="default",
                session_id="sess-default-1",
                row_ids=[id1, id2],
                row_proofs=[
                    RenderedRowProof(row_id=id1, role="user", text="Hello default"),
                    RenderedRowProof(row_id=id2, role="assistant", text="Hi from default"),
                ],
            )
            self.assertTrue(acked, "F1: ack_rendered_rows must accept stock 32-byte BLOB display_identity")

    def test_f1_mark_unseen_rows_reads_stock_blob_display_identity(self) -> None:
        with TemporaryDirectory() as td:
            tmp = Path(td)
            env = make_stock_env(tmp, active_profile="work")
            default_db_path = tmp / "hermes_root" / "state.db"
            with closing(create_stock_db(default_db_path)) as db:
                stock_create_session(db, "sess-default-1", title="Default Chat")
                id1, _di1, _ = stock_append_message(db, "sess-default-1", role="user", content="Hello", timestamp=1000.0)
                id2, di2, uid2 = stock_append_message(db, "sess-default-1", role="assistant", content="First reply", timestamp=1001.0)
                stat_res = default_db_path.stat()
                store = SessionSeenStore(seen_db_path(env["OMH_HOME"]))
                try:
                    scope = SeenScope(
                        os_user=current_os_user(env),
                        authority_root=authority_root_for_environ(env),
                        profile="default",
                        store_dev=stat_res.st_dev,
                        store_ino=stat_res.st_ino,
                    )
                    ok = store.ack(
                        scope,
                        "sess-default-1",
                        SeenWatermark(row_id=id2, first_id=id2, message_uid=uid2, display_identity=di2),
                    )
                    self.assertTrue(ok, "F1: SessionSeenStore.ack must accept bytes display_identity")
                finally:
                    store.close(wait=True)

                # Append new visible activity after receipt
                stock_append_message(db, "sess-default-1", role="assistant", content="New reply", timestamp=1002.0)

            inv = Inventory.read(env)
            default_rows = [r for r in inv.rows if r.profile == "default"]
            self.assertEqual(len(default_rows), 1)
            self.assertTrue(default_rows[0].unseen, "F1: Inventory.read must mark New on stock BLOB display_identity")

    def test_f2_stdio_resume_default_named_and_rotated_provenance_accepted(self) -> None:
        cases = [
            ("default", "sess-default-1", "sess-default-1", STOCK_STDIO_RESUME_DEFAULT),
            ("work", "sess-work-1", "sess-work-1", STOCK_STDIO_RESUME_NAMED_WORK),
            ("default", "sess-rot-parent", "sess-rot-child", STOCK_STDIO_RESUME_ROTATED_FROM_PARENT),
        ]
        for profile, requested_sid, expected_stored_sid, payload in cases:
            with self.subTest(profile=profile, requested_sid=requested_sid):
                with TemporaryDirectory() as td:
                    tmp = Path(td)
                    env = make_stock_env(tmp, active_profile=profile)
                    app, _client = make_app(environ=env)
                    app.launch_profile = profile
                    app.stored_id = expected_stored_sid
                    self.assertNotIn("stored_session_id", payload)
                    self.assertTrue(
                        app._gateway_provenance_ok(
                            payload,
                            profile=profile,
                            session_id=expected_stored_sid,
                            resume=True,
                        ),
                        f"F2: _gateway_provenance_ok rejected stock stdio payload for {profile}/{requested_sid}",
                    )

    def test_f3_system_marker_hidden_in_transcript_and_does_not_mark_new(self) -> None:
        with TemporaryDirectory() as td:
            tmp = Path(td)
            env = make_stock_env(tmp, active_profile="work")
            default_env = make_stock_env(tmp, active_profile="default")
            default_db_path = tmp / "hermes_root" / "state.db"
            with closing(create_stock_db(default_db_path)) as db:
                stock_create_session(db, "sess-default-1", title="Default Chat")
                id1, _, _ = stock_append_message(db, "sess-default-1", role="user", content="Hello", timestamp=1000.0)
                id2, _, _ = stock_append_message(db, "sess-default-1", role="assistant", content="Hi", timestamp=1001.0)
                # Stock-hidden [System: ...] marker
                stock_append_message(db, "sess-default-1", role="user", content="[System: Model switched to gpt-5]", timestamp=1002.0)

            # Ack visible rows 1..2 using default active env
            acked = ack_rendered_rows(
                default_env,
                profile="default",
                session_id="sess-default-1",
                row_ids=[id1, id2],
                row_proofs=[
                    RenderedRowProof(row_id=id1, role="user", text="Hello"),
                    RenderedRowProof(row_id=id2, role="assistant", text="Hi"),
                ],
            )
            self.assertTrue(acked)

            inv = Inventory.read(env)
            row = next(r for r in inv.rows if r.profile == "default")
            self.assertFalse(row.unseen, "F3: [System: ...] marker must not set New")
            transcript = inv.transcript(env, row.local)
            texts = [m["text"] for m in transcript["rows"]]
            self.assertNotIn("[System: Model switched to gpt-5]", texts, "F3: transcript must hide [System: ...] markers")

    def test_f4_rewound_removed_rows_excluded_from_transcript_and_ack(self) -> None:
        with TemporaryDirectory() as td:
            tmp = Path(td)
            env = make_stock_env(tmp, active_profile="default")
            db_path = Path(env["HERMES_HOME"]) / "state.db"
            with closing(create_stock_db(db_path)) as db:
                stock_create_session(db, "sess-rewind", title="Rewind Chat")
                id1, _, _ = stock_append_message(db, "sess-rewind", role="user", content="Keep me", timestamp=1000.0)
                id2, _, _ = stock_append_message(db, "sess-rewind", role="assistant", content="Kept reply", timestamp=1001.0)
                # Rewound rows: active=0, compacted=0
                id3, _, _ = stock_append_message(db, "sess-rewind", role="user", content="Rewound turn", timestamp=1002.0, active=0, compacted=0)
                id4, _, _ = stock_append_message(db, "sess-rewind", role="assistant", content="Rewound reply", timestamp=1003.0, active=0, compacted=0)

            inv = Inventory.read(make_stock_env(tmp, active_profile="work"))
            row = next(r for r in inv.rows if r.profile == "default")
            transcript = inv.transcript(make_stock_env(tmp, active_profile="work"), row.local)
            row_ids = [m["row_id"] for m in transcript["rows"]]
            self.assertEqual(row_ids, [id1, id2], "F4: rewound (active=0, compacted=0) rows must be excluded from transcript")

            acked_rewound = ack_rendered_rows(
                env,
                profile="default",
                session_id="sess-rewind",
                row_ids=[id3, id4],
            )
            self.assertFalse(acked_rewound, "F4: ack_rendered_rows must reject rewound (active=0, compacted=0) rows")

    def test_f5_ack_rendered_rows_matches_multimodal_stock_json(self) -> None:
        with TemporaryDirectory() as td:
            tmp = Path(td)
            env = make_stock_env(tmp, active_profile="default")
            db_path = Path(env["HERMES_HOME"]) / "state.db"
            with closing(create_stock_db(db_path)) as db:
                stock_create_session(db, "sess-mm", title="Multimodal Chat")
                id1, _, _ = stock_append_message(
                    db,
                    "sess-mm",
                    role="user",
                    content=[
                        {"type": "text", "text": "Inspect this"},
                        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
                    ],
                    timestamp=1000.0,
                )
                id2, _, _ = stock_append_message(db, "sess-mm", role="assistant", content="Looks good", timestamp=1001.0)

            acked = ack_rendered_rows(
                env,
                profile="default",
                session_id="sess-mm",
                row_ids=[id1, id2],
                row_proofs=[
                    RenderedRowProof(row_id=id1, role="user", text="Inspect this"),
                    RenderedRowProof(row_id=id2, role="assistant", text="Looks good"),
                ],
            )
            self.assertTrue(acked, "F5: ack_rendered_rows must decode \\x00json: multimodal content")

    def test_hazard_tip_probe_does_not_starve_beyond_64_nonvisible_rows(self) -> None:
        with TemporaryDirectory() as td:
            tmp = Path(td)
            default_env = make_stock_env(tmp, active_profile="default")
            work_env = make_stock_env(tmp, active_profile="work")
            db_path = Path(default_env["HERMES_HOME"]) / "state.db"
            with closing(create_stock_db(db_path)) as db:
                stock_create_session(db, "sess-starve", title="Starve Chat")
                id1, _, _ = stock_append_message(db, "sess-starve", role="user", content="Hello", timestamp=1000.0)
                id2, _, _ = stock_append_message(db, "sess-starve", role="assistant", content="Acked reply", timestamp=1001.0)

            self.assertTrue(
                ack_rendered_rows(
                    default_env,
                    profile="default",
                    session_id="sess-starve",
                    row_ids=[id1, id2],
                    row_proofs=[
                        RenderedRowProof(row_id=id1, role="user", text="Hello"),
                        RenderedRowProof(row_id=id2, role="assistant", text="Acked reply"),
                    ],
                )
            )

            with closing(sqlite3.connect(db_path)) as db:
                # Append 1 genuine visible assistant reply, then >64 model_only / [System: rows
                stock_append_message(db, "sess-starve", role="assistant", content="Unread visible reply", timestamp=1002.0)
                for i in range(70):
                    stock_append_message(
                        db,
                        "sess-starve",
                        role="user",
                        content=f"[System: Noise {i}]",
                        timestamp=1003.0 + i,
                    )

            inv = Inventory.read(work_env)
            row = next(r for r in inv.rows if r.profile == "default")
            self.assertTrue(row.unseen, "Hazard: >64 trailing hidden/model_only rows must not starve New detection")

    def test_hazard_compaction_min_id_does_not_retrigger_new_after_ack(self) -> None:
        with TemporaryDirectory() as td:
            tmp = Path(td)
            default_env = make_stock_env(tmp, active_profile="default")
            work_env = make_stock_env(tmp, active_profile="work")
            db_path = Path(default_env["HERMES_HOME"]) / "state.db"
            with closing(create_stock_db(db_path)) as db:
                stock_create_session(db, "sess-compact", title="Compaction Chat")
                id1, di1, uid1 = stock_append_message(db, "sess-compact", role="user", content="Protected tail", timestamp=1000.0)
                # Compaction marks id1 compacted=1, active=0 and inserts copy at id2 with SAME display_identity
                db.execute("UPDATE messages SET active = 0, compacted = 1 WHERE id = ?", (id1,))
                db.commit()
                id2, di2, uid2 = stock_append_message(
                    db,
                    "sess-compact",
                    role="user",
                    content="Protected tail",
                    timestamp=1000.0,
                    display_identity=di1,
                    message_uid=uid1,
                )
                self.assertEqual(di1, di2)

            self.assertTrue(
                ack_rendered_rows(
                    default_env,
                    profile="default",
                    session_id="sess-compact",
                    row_ids=[id2],
                    row_proofs=[RenderedRowProof(row_id=id2, role="user", text="Protected tail")],
                )
            )

            # A second compaction copies the same protected tail again without any new visible message
            with closing(sqlite3.connect(db_path)) as db:
                db.execute("UPDATE messages SET active = 0, compacted = 1 WHERE id = ?", (id2,))
                db.commit()
                stock_append_message(
                    db,
                    "sess-compact",
                    role="user",
                    content="Protected tail",
                    timestamp=1000.0,
                    display_identity=di1,
                    message_uid=uid1,
                )

            inv = Inventory.read(work_env)
            row = next(r for r in inv.rows if r.profile == "default")
            self.assertFalse(row.unseen, "Hazard: compaction copy sharing MIN(id) must not retrigger New")

    def test_hazard_offscreen_block_not_acked_and_store_mutation_rejected(self) -> None:
        with TemporaryDirectory() as td:
            tmp = Path(td)
            env = make_stock_env(tmp, active_profile="default")
            db_path = Path(env["HERMES_HOME"]) / "state.db"
            with closing(create_stock_db(db_path)) as db:
                stock_create_session(db, "sess-race", title="Race Chat")
                id1, _, _ = stock_append_message(db, "sess-race", role="user", content="Hello", timestamp=1000.0)
                stat_res = db_path.stat()
                wrong_identity = (stat_res.st_dev, stat_res.st_ino + 999999)

            # Mutated store identity must fail closed
            self.assertFalse(
                ack_rendered_rows(
                    env,
                    profile="default",
                    session_id="sess-race",
                    row_ids=[id1],
                    row_proofs=[RenderedRowProof(row_id=id1, role="user", text="Hello")],
                    expected_identity=wrong_identity,
                )
            )

            # Offscreen block (not in transcript.last_taken_blocks) must stay pending, not acked
            app, _client = make_app(environ=env)
            app.launch_profile = "default"
            app.stored_id = "sess-race"
            offscreen_block = object()
            proof = RenderedRowProof(row_id=id1, role="user", text="Hello")
            app.transcript.blocks.append(offscreen_block)
            app.transcript.last_taken_blocks = []
            app._pending_transcript_acks.append(("default", "sess-race", offscreen_block, proof))
            app._flush_pending_transcript_acks(80, 24)
            self.assertEqual(len(app._pending_transcript_acks), 1)

    def test_f5_resume_render_receipt_stock_multimodal_and_literal_prefixes(self) -> None:
        with TemporaryDirectory() as td:
            tmp = Path(td)
            env = make_stock_env(tmp, active_profile="default")
            db_path = Path(env["HERMES_HOME"]) / "state.db"
            with closing(create_stock_db(db_path)) as db:
                stock_create_session(db, "sess-mm-resume", title="Multimodal Resume")
                id1, _, _ = stock_append_message(db, "sess-mm-resume", role="user", content="Init Q", timestamp=1000.0)
                id2, _, _ = stock_append_message(db, "sess-mm-resume", role="assistant", content="Init A", timestamp=1001.0)

                stock_create_session(db, "sess-lit-prefix", title="Literal Prefixes")
                lit_init_u, _, _ = stock_append_message(db, "sess-lit-prefix", role="user", content="Init L", timestamp=1000.0)
                lit_init_a, _, _ = stock_append_message(db, "sess-lit-prefix", role="assistant", content="Init LA", timestamp=1001.0)

            self.assertTrue(
                ack_rendered_rows(
                    env,
                    profile="default",
                    session_id="sess-mm-resume",
                    row_ids=[id1, id2],
                    row_proofs=[
                        RenderedRowProof(row_id=id1, role="user", text="Init Q"),
                        RenderedRowProof(row_id=id2, role="assistant", text="Init A"),
                    ],
                )
            )
            self.assertTrue(
                ack_rendered_rows(
                    env,
                    profile="default",
                    session_id="sess-lit-prefix",
                    row_ids=[lit_init_u, lit_init_a],
                    row_proofs=[
                        RenderedRowProof(row_id=lit_init_u, role="user", text="Init L"),
                        RenderedRowProof(row_id=lit_init_a, role="assistant", text="Init LA"),
                    ],
                )
            )

            lit_json_str = "\x00json:[{\"type\": \"text\", \"text\": \"spoof\"}]"
            lit_nonstock_str = "\x00hermes_content_v1:[{\"type\": \"text\", \"text\": \"literal\"}]"
            with closing(sqlite3.connect(db_path)) as db:
                id3, _, _ = stock_append_message(
                    db,
                    "sess-mm-resume",
                    role="user",
                    content=[
                        {"type": "text", "text": "Look at this"},
                        {"type": "image_url", "image_url": {"url": "https://example.com/a.png"}},
                    ],
                    timestamp=2000.0,
                )
                id4, _, _ = stock_append_message(db, "sess-mm-resume", role="assistant", content="Saw your image", timestamp=2001.0)

                lit1, _, _ = stock_append_message(db, "sess-lit-prefix", role="user", content=lit_json_str, timestamp=2002.0)
                lit2, _, _ = stock_append_message(db, "sess-lit-prefix", role="user", content=lit_nonstock_str, timestamp=2003.0)
                lit3, _, _ = stock_append_message(db, "sess-lit-prefix", role="assistant", content="Literal reply", timestamp=2004.0)

                stock_create_session(db, "sess-corrupt", title="Corrupt")
                db.execute(
                    "INSERT INTO messages (session_id, role, content, timestamp, active, compacted) VALUES (?, ?, ?, ?, 1, 0)",
                    ("sess-corrupt", "assistant", "\x00json:{bad json", 2005.0),
                )
                bad1 = int(db.execute("SELECT last_insert_rowid()").fetchone()[0])
                db.execute(
                    "INSERT INTO messages (session_id, role, content, timestamp, active, compacted) VALUES (?, ?, ?, ?, 1, 0)",
                    ("sess-corrupt", "assistant", "\x00json:[{\"type\": \"unknown_future_part\"}]", 2006.0),
                )
                bad2 = int(db.execute("SELECT last_insert_rowid()").fetchone()[0])
                db.commit()

            def _row_for(sid: str):
                inv = Inventory.read(env)
                return next(r for r in inv.rows if r.profile == "default" and sid in r.lineage)

            # 1. True stock multimodal resume -> pre-paint stays unseen -> foreground _render() clears New
            self.assertTrue(_row_for("sess-mm-resume").unseen)
            mm_resume_payload = {
                "session_id": "mm-rt-1",
                "resumed": "sess-mm-resume",
                "session_key": "sess-mm-resume",
                "messages_omitted": False,
                "info": {"profile_name": "default"},
                "messages": [
                    {"role": "user", "text": "Init Q", "timestamp": 1000.0, "row_id": id1},
                    {"role": "assistant", "text": "Init A", "timestamp": 1001.0, "row_id": id2},
                    {"role": "user", "text": "Look at this\nhttps://example.com/a.png", "timestamp": 2000.0, "row_id": id3},
                    {"role": "assistant", "text": "Saw your image", "timestamp": 2001.0, "row_id": id4},
                ],
            }
            app_mm, _ = make_app(environ=env)
            try:
                app_mm.launch_profile = "default"
                app_mm._on_session_resumed("sess-mm-resume", mm_resume_payload)
                self.assertTrue(_row_for("sess-mm-resume").unseen, "Pre-paint resume must not clear New")
                app_mm._render()
                self.assertIsNotNone(app_mm.last_seen_ack)
                self.assertTrue(app_mm.last_seen_ack.result(timeout=5))
                self.assertFalse(_row_for("sess-mm-resume").unseen, "Foreground paint must clear New for stock multimodal")
            finally:
                if app_mm.seen_store is not None:
                    app_mm.seen_store.close(wait=True)

            # 2. Literal \x00json: (double-encoded) and \x00hermes_content_v1: strings stay literal, not decoded
            self.assertTrue(_row_for("sess-lit-prefix").unseen)
            lit_resume_payload = {
                "session_id": "lit-rt-1",
                "resumed": "sess-lit-prefix",
                "session_key": "sess-lit-prefix",
                "messages_omitted": False,
                "info": {"profile_name": "default"},
                "messages": [
                    {"role": "user", "text": "Init L", "timestamp": 1000.0, "row_id": lit_init_u},
                    {"role": "assistant", "text": "Init LA", "timestamp": 1001.0, "row_id": lit_init_a},
                    {"role": "user", "text": lit_json_str, "timestamp": 2002.0, "row_id": lit1},
                    {"role": "user", "text": lit_nonstock_str, "timestamp": 2003.0, "row_id": lit2},
                    {"role": "assistant", "text": "Literal reply", "timestamp": 2004.0, "row_id": lit3},
                ],
            }
            app_lit, _ = make_app(environ=env)
            try:
                app_lit.launch_profile = "default"
                app_lit._on_session_resumed("sess-lit-prefix", lit_resume_payload)
                self.assertTrue(_row_for("sess-lit-prefix").unseen)
                app_lit._render()
                self.assertIsNotNone(app_lit.last_seen_ack)
                self.assertTrue(app_lit.last_seen_ack.result(timeout=5))
                self.assertFalse(_row_for("sess-lit-prefix").unseen)
            finally:
                if app_lit.seen_store is not None:
                    app_lit.seen_store.close(wait=True)

            # 3. Corrupt/unsupported \x00json: rows stay conservative (not ackable)
            self.assertFalse(
                ack_rendered_rows(
                    env,
                    profile="default",
                    session_id="sess-corrupt",
                    row_ids=[bad1, bad2],
                    row_proofs=[
                        RenderedRowProof(row_id=bad1, role="assistant", text="\x00json:{bad json"),
                        RenderedRowProof(row_id=bad2, role="assistant", text="\x00json:[{\"type\": \"unknown_future_part\"}]"),
                    ],
                )
            )


if __name__ == "__main__":
    unittest.main()
