"""Unfinished-work (WIP) stewardship: idle sessions without /goal, stopped cards, unreleased merges, and open PRs."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import types
import unittest
from unittest import mock

from _module_patch import patch_module_stubs

from omh.plugin_bundle.omh import card_contract, pr_delivery, stewardship, stewardship_wip, todo_store

try:
    from hermes_cli import kanban_db as kb, kanban_db_connect as kbc, kanban_db_notify as notify
    import test_stewardship as base
except ImportError:
    kb = None
    kbc = None
    notify = None
    base = None

BOT = "bot-chat-1"
_ISOLATED_ENV_KEYS = (
    "HERMES_DELEGATED_CHILD_CONTEXT",
    "HERMES_SUPERVISED_CHILD",
    "HERMES_KANBAN_TASK",
    "HERMES_KANBAN_BOARD",
    "HERMES_KANBAN_DB",
    "HERMES_KANBAN_WORKSPACE",
    "HERMES_KANBAN_RUN_ID",
)


def _clean_env_overrides(home: Path) -> dict[str, str]:
    return {
        "HOME": str(home.parent),
        "HERMES_HOME": str(home),
        "HERMES_KANBAN_HOME": str(home),
        "OMH_HOME": str(home / "omh"),
    }


def _setup_standalone_hermes_shim(home: Path, now_box: list[float]):
    """Lightweight SQLite-backed hermes_cli shim when pytest runs without a Hermes checkout."""
    db_path = home / "kanban.db"

    def _connect() -> sqlite3.Connection:
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        with conn:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS tasks ("
                "id TEXT PRIMARY KEY, title TEXT, body TEXT, assignee TEXT, status TEXT, "
                "created_by TEXT, created_at REAL, completed_at REAL, workspace_kind TEXT, "
                "workspace_path TEXT, idempotency_key TEXT UNIQUE, max_runtime_seconds INT, "
                "result TEXT, current_run_id INT, session_id TEXT, block_kind TEXT, "
                "completion_contract TEXT DEFAULT 'local-only', scheduled_until REAL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS task_runs ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, started_at REAL, ended_at REAL, "
                "summary TEXT, metadata TEXT)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS task_events ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, kind TEXT, payload TEXT, created_at REAL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS task_comments ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, author TEXT, body TEXT, created_at REAL)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS task_links (parent_id TEXT, child_id TEXT)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS kanban_notify_subs ("
                "task_id TEXT, platform TEXT, chat_id TEXT, chat_type TEXT, thread_id TEXT, "
                "notifier_profile TEXT, delivery_mode TEXT, last_event_id INT DEFAULT 0)"
            )
        return conn

    @contextmanager
    def connect_closing(board: str = "default"):
        conn = _connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def write_txn(conn: sqlite3.Connection):
        with conn:
            yield

    counter = [0]

    def create_task(conn, *, title, body, assignee="default", created_by="default",
                    idempotency_key=None, workspace_kind="scratch", workspace_path="",
                    max_runtime_seconds=900, initial_status="running", **_kw):
        counter[0] += 1
        tid = f"t_{counter[0]:08x}"
        with conn:
            conn.execute(
                "INSERT INTO tasks (id, title, body, assignee, status, created_by, created_at, "
                "workspace_kind, workspace_path, idempotency_key, max_runtime_seconds) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (tid, title, body, assignee, initial_status, created_by, now_box[0],
                 workspace_kind, workspace_path, idempotency_key, max_runtime_seconds),
            )
            conn.execute(
                "INSERT INTO task_events (task_id, kind, payload, created_at) VALUES (?,?,?,?)",
                (tid, "created", "{}", now_box[0]),
            )
        return tid

    def promote_task(conn, task_id, *, actor="", reason=""):
        with conn:
            conn.execute("UPDATE tasks SET status = 'ready' WHERE id = ?", (task_id,))
            conn.execute(
                "INSERT INTO task_events (task_id, kind, payload, created_at) VALUES (?,?,?,?)",
                (task_id, "promoted", json.dumps({"actor": actor, "reason": reason}), now_box[0]),
            )
        return True, "promoted"

    def complete_task(conn, task_id, *, summary="", metadata=None):
        with conn:
            cur = conn.execute(
                "INSERT INTO task_runs (task_id, started_at, ended_at, summary, metadata) VALUES (?,?,?,?,?)",
                (task_id, now_box[0], now_box[0], summary, json.dumps(metadata) if metadata else None),
            )
            conn.execute(
                "UPDATE tasks SET status = 'done', completed_at = ?, result = ?, current_run_id = ? WHERE id = ?",
                (now_box[0], summary, cur.lastrowid, task_id),
            )
            conn.execute(
                "INSERT INTO task_events (task_id, kind, payload, created_at) VALUES (?,?,?,?)",
                (task_id, "completed", json.dumps({"summary": summary}), now_box[0]),
            )
        return True

    def get_task(conn, task_id):
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return types.SimpleNamespace(**dict(row)) if row else None

    def latest_summary(conn, task_id):
        row = conn.execute("SELECT summary FROM task_runs WHERE task_id = ? ORDER BY id DESC LIMIT 1", (task_id,)).fetchone()
        return row["summary"] if row and row["summary"] else ""

    def add_comment(conn, task_id, author, body):
        with conn:
            conn.execute(
                "INSERT INTO task_comments (task_id, author, body, created_at) VALUES (?,?,?,?)",
                (task_id, author, body, now_box[0]),
            )
            conn.execute(
                "INSERT INTO task_events (task_id, kind, payload, created_at) VALUES (?,?,?,?)",
                (task_id, "commented", json.dumps({"author": author}), now_box[0]),
            )

    def list_comments(conn, task_id):
        rows = conn.execute("SELECT * FROM task_comments WHERE task_id = ? ORDER BY id", (task_id,)).fetchall()
        return [types.SimpleNamespace(**dict(r)) for r in rows]

    def add_notify_sub(conn, *, task_id, platform, chat_id, chat_type="dm", thread_id=None,
                       notifier_profile="default", delivery_mode="wake"):
        with conn:
            conn.execute(
                "INSERT INTO kanban_notify_subs (task_id, platform, chat_id, chat_type, thread_id, notifier_profile, delivery_mode) "
                "VALUES (?,?,?,?,?,?,?)",
                (task_id, platform, chat_id, chat_type, thread_id, notifier_profile, delivery_mode),
            )

    def list_notify_subs(conn, task_id):
        return [dict(r) for r in conn.execute("SELECT * FROM kanban_notify_subs WHERE task_id = ?", (task_id,)).fetchall()]

    def remove_notify_sub(conn, *, task_id, platform, chat_id, thread_id=None):
        with conn:
            conn.execute("DELETE FROM kanban_notify_subs WHERE task_id = ? AND platform = ? AND chat_id = ?", (task_id, platform, chat_id))

    def rewind_notify_cursor(conn, *, task_id, platform, chat_id, thread_id=None, claimed_cursor=0, old_cursor=0):
        with conn:
            conn.execute(
                "UPDATE kanban_notify_subs SET last_event_id = ? WHERE task_id = ? AND platform = ? AND chat_id = ?",
                (old_cursor, task_id, platform, chat_id),
            )

    pkg = types.ModuleType("hermes_cli")
    mod_db = types.ModuleType("hermes_cli.kanban_db")
    mod_db.create_task = create_task
    mod_db.promote_task = promote_task
    mod_db.complete_task = complete_task
    mod_db.get_task = get_task
    mod_db.latest_summary = latest_summary
    mod_db.add_comment = add_comment
    mod_db.list_comments = list_comments
    mod_db.write_txn = write_txn
    mod_conn = types.ModuleType("hermes_cli.kanban_db_connect")
    mod_conn.connect_closing = connect_closing
    mod_notify = types.ModuleType("hermes_cli.kanban_db_notify")
    mod_notify.add_notify_sub = add_notify_sub
    mod_notify.list_notify_subs = list_notify_subs
    mod_notify.remove_notify_sub = remove_notify_sub
    mod_notify.rewind_notify_cursor = rewind_notify_cursor
    pkg.kanban_db = mod_db
    pkg.kanban_db_connect = mod_conn
    pkg.kanban_db_notify = mod_notify
    return {
        "hermes_cli": pkg,
        "hermes_cli.kanban_db": mod_db,
        "hermes_cli.kanban_db_connect": mod_conn,
        "hermes_cli.kanban_db_notify": mod_notify,
    }, mod_db, mod_conn, mod_notify


def _unfinished_work_without_goal_files_one_card() -> None:
    """Done-when acceptance proof: an idle desktop session without /goal files one card, wakes owner, and never duplicates."""
    now = 1_800_000_000.0
    now_box = [now]
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp) / ".hermes"
        home.mkdir(parents=True)
        (home / "omh").mkdir(parents=True)
        (home / "config.yaml").write_text(
            "plugins:\n  entries:\n    omh:\n      settings:\n        main_session: free\n        stewardship: on\n",
            encoding="utf-8",
        )
        db = sqlite3.connect(home / "state.db")
        with db:
            db.execute(
                "CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, title TEXT, session_key TEXT, origin_json TEXT, "
                "parent_session_id TEXT, started_at REAL, ended_at REAL, last_activity_at REAL, archived INT DEFAULT 0, hidden INT DEFAULT 0)"
            )
            db.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, tool_calls TEXT)")
            db.execute("CREATE TABLE state_meta (key TEXT PRIMARY KEY, value TEXT)")
            db.execute(
                "INSERT INTO sessions (id, source, title, session_key, origin_json, started_at, last_activity_at) VALUES (?,?,?,?,?,?,?)",
                (BOT, "desktop", "Bot Chat", f"agent:main:local:dm:{BOT}",
                 json.dumps({"platform": "local", "chat_id": BOT, "chat_type": "dm"}), now - 200, now - 100),
            )
            sid = "local-wip-desk-1"
            db.execute(
                "INSERT INTO sessions (id, source, title, session_key, origin_json, started_at, last_activity_at) VALUES (?,?,?,?,?,?,?)",
                (sid, "desktop", "Finish billing webhook retry", f"agent:main:local:dm:{sid}",
                 json.dumps({"platform": "local", "chat_id": sid, "chat_type": "dm"}), now - 3 * stewardship_wip.DAY, now - 2 * stewardship_wip.DAY),
            )
            db.execute("INSERT INTO messages (session_id, role, content) VALUES (?,?,?)", (sid, "user", "Add retry backoff for webhook errors"))
            db.execute(
                "INSERT INTO messages (session_id, role, content) VALUES (?,?,?)",
                (sid, "assistant", "Implemented the retry helper. Next step: run the local unit tests and verify backoff caps."),
            )
        db.close()

        saved_env = {k: os.environ.get(k) for k in (*_ISOLATED_ENV_KEYS, "HOME", "HERMES_HOME", "HERMES_KANBAN_HOME", "OMH_HOME")}
        patcher = None
        try:
            for k in _ISOLATED_ENV_KEYS:
                os.environ.pop(k, None)
            os.environ.update(_clean_env_overrides(home))
            if kb is None:
                shim_modules, mod_db, mod_conn, mod_notify = _setup_standalone_hermes_shim(home, now_box)
                patcher = patch_module_stubs(shim_modules)
                patcher.start()
            else:
                mod_db, mod_conn, mod_notify = kb, kbc, notify

            # First pass: files exactly one WIP card for the desktop session without /goal.
            lines = stewardship.tend(home, now)
            assert any("Unfinished session: Finish billing webhook retry" in line for line in lines), lines
            with mod_conn.connect_closing(board="default") as conn:
                cards = conn.execute("SELECT * FROM tasks WHERE idempotency_key LIKE 'omh-steward:wip:session:%'").fetchall()
                assert len(cards) == 1, f"expected 1 WIP card, got {len(cards)}"
                card = cards[0]
                assert card_contract.read(card["body"])[0] == ""
                # A read-only diagnosis cannot query state.db: the card names the tool that reads the chat.
                assert f'session_search(session_id="{sid}")' in card["body"], card["body"]
                subs = mod_notify.list_notify_subs(conn, card["id"])
                assert len(subs) == 1 and (subs[0]["chat_id"], subs[0]["delivery_mode"]) == (BOT, "wake")
                # Diagnosis worker remains strictly read-only.
                assert stewardship.diagnosis_tool_block(home, card["id"], dict(card), "write_file", {"path": "other.py"}) is not None
                # Complete diagnosis card -> wakes owner.
                assert mod_db.complete_task(conn, card["id"], summary="Local unit tests still need to run; no release or external send needed.")

            # Owner receives brief with local-vs-approval boundary and answers.
            briefed = stewardship.brief(home, "turn-wip-1", f"[kanban] Task {card['id']} completed.")
            assert briefed is not None
            assert "Local unit tests still need to run" in briefed["context"]
            assert "Merge, release, messages to people, spending, and deletion wait for the person." in briefed["context"]
            stewardship.answered("turn-wip-1", BOT, "Ack: billing webhook retry tests were never run.\nDecision: run local unit tests now and report back.")
            with mod_conn.connect_closing(board="default") as conn:
                comments = mod_db.list_comments(conn, card["id"])
                assert len(comments) == 1
                assert comments[0].author == f"owner:{BOT}"
                assert "Decision: run local unit tests now" in comments[0].body

            # Second pass: files nothing new (zero duplicates).
            lines2 = stewardship.tend(home, now + 1800)
            assert not any("filed" in line for line in lines2), lines2
            with mod_conn.connect_closing(board="default") as conn:
                cards_after = conn.execute("SELECT * FROM tasks WHERE idempotency_key LIKE 'omh-steward:wip:%'").fetchall()
                assert len(cards_after) == 1
        finally:
            stewardship._briefed.clear()
            if patcher is not None:
                patcher.stop()
            for k, v in saved_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


class StewardshipAcceptanceTests(unittest.TestCase):
    def test_unfinished_work_without_goal_files_one_card(self) -> None:
        _unfinished_work_without_goal_files_one_card()


class LocalEvidenceTests(unittest.TestCase):
    """Use the same SQLite fixtures with and without a Hermes checkout."""

    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / ".hermes"
        self.home.mkdir()
        self.omh = self.home / "omh"
        self.omh.mkdir()
        self.now = 1_800_000_000.0
        self.enterContext(mock.patch.dict(os.environ, _clean_env_overrides(self.home)))
        self.enterContext(mock.patch.object(stewardship_wip, "_omh_home", return_value=self.omh))
        _, self.board, connection, _ = _setup_standalone_hermes_shim(self.home, [self.now])
        self.conn = self.enterContext(connection.connect_closing())
        with sqlite3.connect(self.home / "state.db") as db:
            db.executescript("""
                CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT, source TEXT, parent_session_id TEXT,
                                       model_config TEXT, ended_at REAL, end_reason TEXT, last_activity_at REAL,
                                       session_key TEXT, origin_json TEXT);
                CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, tool_calls TEXT);
                CREATE TABLE state_meta (key TEXT PRIMARY KEY, value TEXT);
            """)
        db.close()

    def chat(self, sid, reply, *, tools=0, parent="", model_config=None):
        with sqlite3.connect(self.home / "state.db") as db:
            db.execute("INSERT INTO sessions VALUES (?, ?, 'desktop', ?, ?, NULL, NULL, ?, NULL, NULL)",
                       (sid, sid, parent, json.dumps(model_config or {}), self.now - 2 * stewardship_wip.DAY))
            db.executemany("INSERT INTO messages (session_id, role, content) VALUES (?, ?, ?)",
                           [(sid, "user", "Status?"), *[(sid, "tool", "OK")] * tools, (sid, "assistant", reply)])
        db.close()

    def keys(self):
        return [finding[0].rsplit(":", 1)[0] for _, run in stewardship_wip.checks(self.conn, self.home, self.now) for finding in run()]

    def done(self, summary, **metadata):
        task = self.board.create_task(self.conn, title="Status", body="")
        self.board.complete_task(self.conn, task, summary=summary, metadata=metadata)
        self.conn.execute("UPDATE tasks SET completed_at = ? WHERE id = ?", (self.now - stewardship_wip.DAY, task))

    def test_every_actionable_pr_is_read_and_state_stays_with_its_own(self):
        both = stewardship_wip._pr_evidence("acme/app#42 still has failing CI. acme/app#43 needs rebase.")
        self.assertEqual([slug for slug, item in both.items() if item.action], ["acme/app#42", "acme/app#43"])
        text = "acme/app#42 released in v1. acme/app#43 merged to main, not yet released."
        self.assertEqual([key for key, item in stewardship_wip._pr_evidence(text).items() if item.needs_release()], ["acme/app#43"])
        text = "acme/app#42 merged to main, not yet released. acme/app#43 still open with failing CI."
        self.assertEqual([key for key, item in stewardship_wip._pr_evidence(text).items() if item.needs_release()], ["acme/app#42"])
        text = "acme/app#42 merged to main. acme/app#43 still has failing CI."
        self.assertEqual({key for key, item in stewardship_wip._pr_evidence(text).items() if item.settled}, {"acme/app#42"})

    def test_shared_subjects_and_same_number_in_different_repositories(self):
        self.done("acme/app#42 and acme/lib#42 have failing CI. acme/app#42 merged to main.")
        self.assertEqual(self.keys(), ["wip:pr:acme/lib#42"])

    def test_a_dependency_merge_does_not_settle_its_consumer(self):
        self.chat("older", "acme/app#42 and acme/lib#43 have failing CI.")
        self.done("acme/app#42 needs rebase after acme/lib#43 merged to main.")
        self.assertEqual(self.keys(), ["wip:pr:acme/app#42"])

    def test_conditional_shared_subject_is_not_a_merge(self):
        self.chat("older", "acme/app#42 and acme/lib#43 have failing CI.")
        self.done("Once acme/app#42 and acme/lib#43 are merged to main, release them.")
        self.assertCountEqual(self.keys(), ["wip:pr:acme/app#42", "wip:pr:acme/lib#43"])
        self.done("acme/app#42 and acme/lib#43 were merged to main.")
        self.assertEqual(self.keys(), [])

    def test_grace_covers_the_same_pr_in_older_cards_and_idle_sessions(self):
        self.chat("older", "acme/app#42 has failing CI. acme/lib#42 needs rebase.")
        self.done("acme/app#42 needs rebase.")
        card = self.board.create_task(self.conn, title="New", body="")
        self.board.complete_task(self.conn, card, summary="acme/app#42 has failing CI.")
        self.now += 60
        self.assertEqual(self.keys(), ["wip:pr:acme/lib#42"])
        self.now += stewardship_wip.DAY - 60
        self.assertCountEqual(self.keys(), ["wip:pr:acme/app#42", "wip:pr:acme/lib#42"])

    def test_wait_for_a_full_day_after_close_before_following_up(self):
        self.done("acme/app#42 has failing CI.")
        self.now -= 1
        self.assertEqual(self.keys(), [])
        self.now += 1
        self.assertEqual(self.keys(), ["wip:pr:acme/app#42"])

    def test_distinct_actions_survive_coverage_and_release_in_one_session(self):
        self.chat("long", "acme/app#42 has failing CI and acme/app#43 needs rebase. "
                  "acme/app#44 merged to main, but not yet released. acme/app#45 has changes requested.", tools=30)
        self.board.create_task(self.conn, title="Monitor acme/app#42", body="")
        self.assertCountEqual(self.keys(), ["wip:pr:acme/app#43", "wip:pr:acme/app#45", "wip:release:acme/app#44"])

    def test_summary_status_only_applies_to_the_corresponding_pr(self):
        self.done("acme/app#42 released in v1. acme/app#43 merged to main, not yet released. "
                  "acme/app#44 has failing CI. acme/app#45 needs rebase.")
        self.done("acme/app#42 merged, not yet released. acme/app#43 merged, not yet released.")
        self.done("acme/app#46 merged to main. acme/app#47 not yet released.")
        self.assertCountEqual(self.keys(), ["wip:release:acme/app#43", "wip:pr:acme/app#44", "wip:pr:acme/app#45"])

    def test_explicit_metadata_never_settles_every_reference(self):
        self.done("acme/app#42 has failing CI. acme/app#43 has failing CI.",
                  published_pr="https://github.com/acme/app/pull/42", merged=True, released=True)
        self.assertEqual(self.keys(), ["wip:pr:acme/app#43"])

    def test_compaction_inherits_open_plan_or_deferral_but_a_fork_does_not(self):
        for parent, deferred in (("open", ""), ("pause", "later"), ("branch", "")):
            self.chat(parent, "Next step: finish.")
            with sqlite3.connect(self.home / "state.db") as db:
                db.execute("UPDATE sessions SET ended_at = ?, end_reason = 'compression' WHERE id = ?", (self.now, parent))
            db.close()
            self.chat(parent + "-child", "Next step: check acme/app#42 failing CI" if deferred else "Noted.",
                      parent=parent, model_config={"_branched_from": parent} if parent == "branch" else {})
            todo_store.write_todo(self.omh, {"schema_version": todo_store.TODO_SCHEMA_VERSION, "session_ref": parent,
                                           "items": [{"text": "Run tests", "state": "pending"}], "deferred_reason": deferred},
                                  hermes_home=self.home)
        # A continuation can contain only tool and assistant rows after rotation.
        with sqlite3.connect(self.home / "state.db") as db:
            db.execute("DELETE FROM messages WHERE session_id = 'open-child' AND role = 'user'")
        db.close()
        self.assertEqual(self.keys(), ["wip:session:open-child"])

    def test_long_turn_preserves_the_request_but_never_overrides_pause(self):
        self.chat("long", "Next step: run tests.", tools=35)
        self.chat("paused", "Next step: ship it.", tools=30)
        with sqlite3.connect(self.home / "state.db") as db:
            db.execute("UPDATE messages SET content = 'Pause this' WHERE session_id = 'paused' AND role = 'user'")
        db.close()
        self.assertEqual(self.keys(), ["wip:session:long"])


if kb is not None and base is not None:

    class StewardshipWipTests(base.StewardshipCase):
        one_report_answered = base.StewardshipTests.one_report_answered

        def add_msg(self, sid: str, role: str, content: str, *, tool_calls: str | None = None) -> None:
            self.sql(
                "INSERT INTO messages (session_id, role, content, tool_calls) VALUES (?,?,?,?)",
                sid, role, content, tool_calls,
            )

        def test_idle_desktop_session_with_open_todo_files_one_card_and_no_duplicate(self) -> None:
            sid = "desk-todo-1"
            self.session(sid, "desktop", title="Port telemetry exporter", idle=2 * stewardship_wip.DAY)
            self.add_msg(sid, "user", "Port the telemetry exporter to the new schema")
            self.add_msg(
                sid, "tool",
                json.dumps({"todos": [{"content": "Update exporter tests", "status": "pending"}, {"content": "Read schema", "status": "completed"}]}),
            )
            self.add_msg(sid, "assistant", "Updated the exporter module; moving to tests next.")
            self.one_report_answered(f"omh-steward:wip:session:{sid}:", BOT)

        def test_idle_session_with_omh_todo_and_deferral_respect(self) -> None:
            omh_home = Path(os.environ["OMH_HOME"])
            digest = stewardship_wip._profile_digest(self.home)
            # Active OMH todo -> files card
            sid_open = "desk-omh-todo"
            self.session(sid_open, "desktop", title="Refactor parser", idle=2 * stewardship_wip.DAY)
            self.add_msg(sid_open, "user", "Refactor parser")
            self.add_msg(sid_open, "assistant", "Started the refactor.")
            p_open = todo_store.todo_path(omh_home, sid_open)
            p_open.parent.mkdir(parents=True, exist_ok=True)
            p_open.write_text(
                json.dumps({
                    "schema_version": todo_store.TODO_SCHEMA_VERSION,
                    "session_ref": sid_open,
                    "profile_digest": digest,
                    "items": [{"text": "Finish parser edge cases", "state": "active"}],
                }),
                encoding="utf-8",
            )
            # Deferred OMH todo -> user pause stands, skipped
            sid_def = "desk-omh-deferred"
            self.session(sid_def, "desktop", title="Deferred migration", idle=2 * stewardship_wip.DAY)
            self.add_msg(sid_def, "user", "Migrate legacy index")
            self.add_msg(sid_def, "assistant", "Next step: run migration.")
            p_def = todo_store.todo_path(omh_home, sid_def)
            p_def.write_text(
                json.dumps({
                    "schema_version": todo_store.TODO_SCHEMA_VERSION,
                    "session_ref": sid_def,
                    "profile_digest": digest,
                    "deferred_reason": "paused by user until next sprint",
                    "items": [{"text": "Run migration", "state": "pending"}],
                }),
                encoding="utf-8",
            )
            self.look()
            self.assertEqual(len(self.filed(f"omh-steward:wip:session:{sid_open}:")), 1)
            self.assertEqual(self.filed(f"omh-steward:wip:session:{sid_def}:"), [])

        def test_unanswered_user_and_interrupted_turn_vs_internal_notification_and_closed(self) -> None:
            # Unanswered user turn -> filed
            self.session("unanswered-1", "desktop", title="Fix cache race", idle=2 * stewardship_wip.DAY)
            self.add_msg("unanswered-1", "user", "Please fix the cache invalidation race")
            # Interrupted turn -> filed
            self.session("interrupted-1", "desktop", title="Build audit script", idle=2 * stewardship_wip.DAY)
            self.add_msg("interrupted-1", "user", "Write the audit script")
            self.add_msg("interrupted-1", "assistant", "Gateway shutting down: this turn was interrupted and will not be run again.")
            # Internal notification as last user row -> NOT unfinished work
            self.session("notif-only", "desktop", title="Subagent notice", idle=2 * stewardship_wip.DAY)
            self.add_msg("notif-only", "user", "Check status")
            self.add_msg("notif-only", "assistant", "All done.")
            self.add_msg("notif-only", "user", "Status: silent [INTERNAL NOTIFICATION — generated by the Hermes gateway]")
            # Clearly closed session -> NOT unfinished work
            self.session("closed-1", "desktop", title="Already shipped", idle=2 * stewardship_wip.DAY)
            self.add_msg("closed-1", "user", "Check the PR")
            self.add_msg("closed-1", "assistant", "Nothing is left on my side.")

            self.look()
            self.assertEqual(len(self.filed("omh-steward:wip:session:unanswered-1:")), 1)
            self.assertEqual(len(self.filed("omh-steward:wip:session:interrupted-1:")), 1)
            self.assertEqual(self.filed("omh-steward:wip:session:notif-only:"), [])
            self.assertEqual(self.filed("omh-steward:wip:session:closed-1:"), [])

        def test_stopped_card_with_nobody_on_it_and_exclusions(self) -> None:
            now = self.clock.now
            with kbc.connect_closing() as conn:
                # 1. Stopped blocked card after gave_up -> filed
                stopped_id = kb.create_task(conn, title="Fix broken loader", body="Goal: fix loader", assignee="default", initial_status="blocked")
                with kb.write_txn(conn):
                    conn.execute("UPDATE tasks SET created_at = ? WHERE id = ?", (now - 7200, stopped_id))
                    conn.execute("INSERT INTO task_events (task_id, kind, payload, created_at) VALUES (?, 'gave_up', '{}', ?)", (stopped_id, now - 3600))
                # 2. Unassigned ready card -> filed
                unassigned_id = kb.create_task(conn, title="Orphaned ready card", body="Goal: run check", assignee=None, initial_status="running")
                with kb.write_txn(conn):
                    conn.execute("UPDATE tasks SET created_at = ? WHERE id = ?", (now - 7200, unassigned_id))
                    conn.execute("UPDATE task_events SET created_at = ? WHERE task_id = ?", (now - 7200, unassigned_id))
                # 3. Running card -> excluded
                running_id = kb.create_task(conn, title="Active worker", body="Goal: running", assignee="default", initial_status="running")
                kb.claim_task(conn, running_id)
                with kb.write_txn(conn):
                    conn.execute("UPDATE tasks SET created_at = ? WHERE id = ?", (now - 7200, running_id))
                # 4. Dependency-blocked card with open parent -> excluded
                parent_id = kb.create_task(conn, title="Parent work", body="Goal: parent", assignee="default", initial_status="running")
                child_id = kb.create_task(conn, title="Child waiting on parent", body="Goal: child", assignee="default", initial_status="blocked")
                with kb.write_txn(conn):
                    conn.execute("UPDATE tasks SET created_at = ?, block_kind = 'dependency' WHERE id = ?", (now - 7200, child_id))
                    conn.execute("INSERT INTO task_links (parent_id, child_id) VALUES (?, ?)", (parent_id, child_id))
                    conn.execute("UPDATE task_events SET created_at = ? WHERE task_id = ?", (now - 7200, child_id))
                # 5. Fresh needs_input card waiting on human (< 24h) -> excluded
                fresh_human_id = kb.create_task(conn, title="Waiting on Danilo", body="Goal: pick option", assignee="default", initial_status="blocked")
                notify.add_notify_sub(conn, task_id=fresh_human_id, platform="local", chat_id=BOT, chat_type="dm", notifier_profile="default", delivery_mode="wake")
                with kb.write_txn(conn):
                    conn.execute("UPDATE tasks SET created_at = ?, block_kind = 'needs_input' WHERE id = ?", (now - 7200, fresh_human_id))
                    conn.execute("UPDATE task_events SET created_at = ? WHERE task_id = ?", (now - 7200, fresh_human_id))
                kb.add_comment(conn, fresh_human_id, "default", "Options are in the body.")
                conn.execute("UPDATE task_events SET created_at = ? WHERE task_id = ?", (now - 7200, fresh_human_id))
                # 6. User-paused card -> excluded
                paused_id = kb.create_task(conn, title="Paused by Danilo", body="Goal: wait", assignee="default", initial_status="blocked")
                with kb.write_txn(conn):
                    conn.execute("UPDATE tasks SET created_at = ?, block_kind = 'user_paused' WHERE id = ?", (now - 3 * stewardship_wip.DAY, paused_id))
                    conn.execute("UPDATE task_events SET created_at = ? WHERE task_id = ?", (now - 3 * stewardship_wip.DAY, paused_id))

            self.look()
            self.assertEqual(len(self.filed(f"omh-steward:wip:card:{stopped_id}:")), 1)
            self.assertEqual(len(self.filed(f"omh-steward:wip:card:{unassigned_id}:")), 1)
            self.assertEqual(self.filed(f"omh-steward:wip:card:{running_id}:"), [])
            self.assertEqual(self.filed(f"omh-steward:wip:card:{child_id}:"), [])
            self.assertEqual(self.filed(f"omh-steward:wip:card:{fresh_human_id}:"), [])
            self.assertEqual(self.filed(f"omh-steward:wip:card:{paused_id}:"), [])
            # Next pass files no duplicate
            before = len(self.filed("omh-steward:wip:card:"))
            self.look(60)
            self.assertEqual(len(self.filed("omh-steward:wip:card:")), before)
            # Nor does a note on the stopped card, once its report is done.
            with kbc.connect_closing() as conn:
                for card in self.filed("omh-steward:wip:card:"):
                    kb.complete_task(conn, card["id"], summary="waiting on a person")
                kb.add_comment(conn, stopped_id, "default", "Still waiting.")
            self.look(3600)
            self.assertEqual(len(self.filed(f"omh-steward:wip:card:{stopped_id}:")), 1)

        def test_merged_work_not_yet_released_files_one_card_and_skips_covered_or_released(self) -> None:
            now = self.clock.now
            with kbc.connect_closing() as conn:
                # 1. Done card reporting merged work not yet released -> filed
                done_unrel = kb.create_task(conn, title="Ship search fix", body="Goal: merge search fix", assignee="default", initial_status="running")
                kb.claim_task(conn, done_unrel)
                kb.complete_task(
                    conn, done_unrel,
                    summary="https://github.com/acme/app/pull/42 merged to main, but not yet released.",
                    metadata={"merged": True, "released": False},
                )
                with kb.write_txn(conn):
                    conn.execute("UPDATE tasks SET completed_at = ? WHERE id = ?", (now - 2 * stewardship_wip.DAY, done_unrel))
                # 2. Done card that already has an open child release card -> skipped
                done_covered = kb.create_task(conn, title="Ship auth fix", body="Goal: merge auth", assignee="default", initial_status="running")
                kb.claim_task(conn, done_covered)
                kb.complete_task(conn, done_covered, summary="https://github.com/acme/app/pull/99 merged to main, not yet released.")
                release_child = kb.create_task(conn, title="Release auth fix", body="Goal: release #99", assignee="default", initial_status="running")
                with kb.write_txn(conn):
                    conn.execute("UPDATE tasks SET completed_at = ? WHERE id = ?", (now - 2 * stewardship_wip.DAY, done_covered))
                    conn.execute("INSERT INTO task_links (parent_id, child_id) VALUES (?, ?)", (done_covered, release_child))

            self.one_report_answered("omh-steward:wip:release:acme/app#42:", BOT)
            self.assertEqual(self.filed("omh-steward:wip:release:acme/app#99:"), [])

        def test_open_pr_needing_action_comes_from_evidence_not_the_ledger_alone(self) -> None:
            now = self.clock.now
            omh_home = Path(os.environ["OMH_HOME"])
            old_iso = datetime.fromtimestamp(now - 2 * stewardship_wip.DAY, tz=timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            # 1. Ledger PR open > 1 day with no live card -> filed
            path = pr_delivery.opened_prs_path(omh_home, self.home)
            path.parent.mkdir(parents=True, exist_ok=True)
            rows = [
                {
                    "schema_version": pr_delivery.OPENED_PR_SCHEMA_VERSION,
                    "url": "https://github.com/rlaope/oh-my-hermes/pull/5001",
                    "repository": "github.com/rlaope/oh-my-hermes",
                    "number": 5001,
                    "head_branch": "bot/fix-one",
                    "session_id": "s-1",
                    "recorded_at": old_iso,
                },
                {
                    "schema_version": pr_delivery.OPENED_PR_SCHEMA_VERSION,
                    "url": "https://github.com/rlaope/oh-my-hermes/pull/5002",
                    "repository": "github.com/rlaope/oh-my-hermes",
                    "number": 5002,
                    "head_branch": "bot/fix-two",
                    "session_id": "s-2",
                    "recorded_at": old_iso,
                },
            ]
            path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            # PR #5002 is already tracked on a live card -> skipped
            with kbc.connect_closing() as conn:
                live = kb.create_task(
                    conn, title="Watch PR #5002", body="Tracking https://github.com/rlaope/oh-my-hermes/pull/5002",
                    assignee="default", initial_status="running",
                )
                with kb.write_txn(conn):
                    conn.execute("UPDATE tasks SET created_at = ? WHERE id = ?", (now - 100, live))
            # 2. Idle session mentioning an open PR with failing CI -> filed once as wip:pr, NOT duplicated as wip:session
            sid = "desk-pr-ci"
            self.session(sid, "desktop", title="Fix drag-drop PR", idle=2 * stewardship_wip.DAY)
            self.add_msg(sid, "user", "Check the drag-drop PR")
            self.add_msg(sid, "assistant", "Opened https://github.com/rlaope/oh-my-hermes/pull/5003 — CI failed on test_tui; haven't checked CI logs yet.")

            self.look()
            # A ledger entry alone is no evidence that anything needs doing.
            self.assertEqual(self.filed("omh-steward:wip:pr:rlaope/oh-my-hermes#5001:"), [])
            self.assertEqual(self.filed("omh-steward:wip:pr:rlaope/oh-my-hermes#5002:"), [])
            self.assertEqual(len(self.filed("omh-steward:wip:pr:rlaope/oh-my-hermes#5003:")), 1)
            self.assertEqual(self.filed(f"omh-steward:wip:session:{sid}:"), [], "PR session must not also file a session card")

        def test_personal_messaging_pauses_and_live_card_sessions_are_left_alone(self) -> None:
            # 1. Messaging platform (telegram) -> left alone
            self.session("tg-chat-1", "telegram", title="Work topic on telegram", idle=2 * stewardship_wip.DAY, local=False)
            self.add_msg("tg-chat-1", "user", "Remind me to finish this")
            self.add_msg("tg-chat-1", "assistant", "Next step: deploy fix.")
            # 2. Local session with non-local origin_json -> left alone
            self.session("wa-chat-1", "desktop", title="WhatsApp bridge", idle=2 * stewardship_wip.DAY, local=False)
            self.add_msg("wa-chat-1", "user", "Check open step")
            self.add_msg("wa-chat-1", "assistant", "Next step: follow up.")
            # 3. Personal-life desktop session -> left alone
            self.session("personal-1", "desktop", title="Dealing with grief and therapy", idle=2 * stewardship_wip.DAY)
            self.add_msg("personal-1", "user", "Help me process my father's death")
            self.add_msg("personal-1", "assistant", "Next step: talk to your therapist.")
            # 4. User-paused desktop session -> left alone
            self.session("paused-1", "desktop", title="Refactor indexer", idle=2 * stewardship_wip.DAY)
            self.add_msg("paused-1", "user", "Pause this for now, deixa pra depois")
            self.add_msg("paused-1", "assistant", "Understood, paused. Next step waits until you resume.")
            self.session("url-1", "desktop", title="Site check", idle=2 * stewardship_wip.DAY)
            self.add_msg("url-1", "user", "Is the site up?")
            self.add_msg("url-1", "assistant", "The older links still open the app.")
            # 5. Session idle < 1 day -> left alone
            self.session("recent-1", "desktop", title="Active today", idle=3600)
            self.add_msg("recent-1", "user", "Add validation")
            self.add_msg("recent-1", "assistant", "Next step: write tests.")
            # 6. Session already covered by a live card -> left alone
            self.session("covered-1", "desktop", title="Already on card", idle=2 * stewardship_wip.DAY)
            self.add_msg("covered-1", "user", "Ship feature")
            self.add_msg("covered-1", "assistant", "Next step: finish tests.")
            with kbc.connect_closing() as conn:
                t = kb.create_task(conn, title="Live feature card", body="Goal: ship", assignee="default", initial_status="running")
                notify.add_notify_sub(conn, task_id=t, platform="local", chat_id="covered-1", chat_type="dm", notifier_profile="default", delivery_mode="wake")

            self.look()
            self.assertEqual(self.filed("omh-steward:wip:"), [])

        def chat(self, sid: str, user: str, reply: str, *, title: str = "Work", source: str = "desktop", parent: str | None = None) -> None:
            self.session(sid, source, title=title, idle=2 * stewardship_wip.DAY, parent=parent)
            self.add_msg(sid, "user", user)
            self.add_msg(sid, "assistant", reply)

        def test_private_chats_branches_and_message_text_stay_off_cards(self) -> None:
            self.chat("health", "My biopsy came back positive", "Next step: book the follow up.", title="Health update")
            self.session("tg-root", "telegram", local=False, idle=3 * stewardship_wip.DAY)
            self.chat("tg-branch", "Tidy the list", "Next step: send it.", parent="tg-root")
            self.chat("work", "Rotate the zebra-7 build cache", "Next step: rerun the zebra-7 build.")
            self.look()
            cards = self.filed("omh-steward:wip:")
            self.assertEqual(len(cards), 1)
            self.assertNotIn("zebra-7", cards[0]["body"])

        def test_recorded_pause_and_courtesy_offer_file_nothing(self) -> None:
            self.chat("deferred", "Migrate the index", "https://github.com/acme/app/pull/7 has failing CI.")
            todo_store.write_todo(
                Path(os.environ["OMH_HOME"]),
                {"schema_version": todo_store.TODO_SCHEMA_VERSION, "session_ref": "deferred",
                 "deferred_reason": "paused by user", "items": [{"text": "Migrate", "state": "pending"}]},
                hermes_home=self.home,
            )
            self.chat("courtesy", "Is the server up?", "Yes, the server is up. Want me to check it again tomorrow?")
            with kbc.connect_closing() as conn:
                paused = kb.create_task(conn, title="Held", body="Goal: x", assignee="default", initial_status="blocked")
                kb.add_comment(conn, paused, "default", "Pause this for now")
                with kb.write_txn(conn):
                    conn.execute("UPDATE tasks SET created_at = ?", (self.clock.now - 3 * stewardship_wip.DAY,))
                    conn.execute("UPDATE task_events SET created_at = ?", (self.clock.now - 3 * stewardship_wip.DAY,))
            self.look()
            self.assertEqual(self.filed("omh-steward:wip:"), [])

        def test_pr_is_read_from_its_own_clause_and_never_filed_twice(self) -> None:
            self.chat(
                "two-prs", "Check both PRs",
                "https://github.com/acme/app/pull/42 passed all checks. https://github.com/acme/app/pull/43 still has failing CI.",
            )
            self.chat("not-merged", "Status?", "https://github.com/acme/app/pull/50 is not merged to main and not yet released.")
            self.look()
            self.look(60)
            self.assertEqual(len(self.filed("omh-steward:wip:pr:acme/app#43:")), 1)
            self.assertEqual(self.filed("omh-steward:wip:pr:acme/app#42:"), [])
            self.assertEqual(self.filed("omh-steward:wip:release:"), [])
            self.assertEqual(self.filed("omh-steward:wip:session:two-prs:"), [])

        def test_waiting_cards_and_a_huge_pr_number_do_not_break_the_look(self) -> None:
            then = self.clock.now - 3 * stewardship_wip.DAY
            with kbc.connect_closing() as conn:
                kb.create_task(conn, title="Huge", body="Goal: x acme/app#" + "9" * 4301, assignee="default", initial_status="running")
                asked = kb.create_task(conn, title="Asked", body="Goal: x", assignee="default", initial_status="blocked")
                notify.add_notify_sub(conn, task_id=asked, platform="local", chat_id=BOT, chat_type="dm", notifier_profile="default", delivery_mode="wake")
                with kb.write_txn(conn):
                    conn.execute("UPDATE tasks SET created_at = ?", (then,))
                    conn.execute("UPDATE task_events SET created_at = ?", (then,))
            self.chat("still-seen", "Fix the exporter", "Next step: run the exporter check.")
            self.look()
            self.assertEqual(self.filed(f"omh-steward:wip:card:{asked}:"), [])
            self.assertEqual(len(self.filed("omh-steward:wip:session:still-seen:")), 1)

        def test_old_unfinished_chat_is_not_hidden_by_newer_finished_ones(self) -> None:
            for index in range(85):
                self.chat(f"done-{index}", "Check it", "All done.")
            self.chat("old-one", "Fix the exporter", "Next step: run the exporter check.")
            self.sql("UPDATE sessions SET last_activity_at = ? WHERE id = 'old-one'", self.clock.now - 10 * stewardship_wip.DAY)
            self.look()
            self.assertEqual(len(self.filed("omh-steward:wip:session:old-one:")), 1)

        def test_old_pauses_unmerged_prs_offers_and_renames_file_nothing_extra(self) -> None:
            self.chat("old-pause", "Pause this for now", "Next step: run the check.")
            self.add_msg("old-pause", "user", "thanks")
            self.add_msg("old-pause", "assistant", "Next step: run the check.")
            self.chat("late-health", "Tidy the notes", "Next step: send them.")
            self.add_msg("late-health", "assistant", "The biopsy result is in the notes. Next step: file it.")
            self.chat("unmerged", "Status?", "https://github.com/acme/app/pull/81 has not yet been merged and is not yet released.")
            self.chat("offer", "CI?", "https://github.com/acme/app/pull/82 passed. Want me to check CI again tomorrow?")
            self.chat(
                "mixed", "Both?",
                "https://github.com/acme/app/pull/41 passed, but https://github.com/acme/app/pull/42 has failing CI",
            )
            self.look()
            self.assertEqual(self.filed("omh-steward:wip:release:"), [])
            self.assertEqual(len(self.filed("omh-steward:wip:pr:")), 1)
            self.assertEqual(len(self.filed("omh-steward:wip:pr:acme/app#42:")), 1)
            self.assertEqual(self.filed("omh-steward:wip:session:old-pause:"), [])
            self.assertEqual(self.filed("omh-steward:wip:session:late-health:"), [])
            self.assertEqual(self.filed("omh-steward:wip:session:offer:"), [])
            with kbc.connect_closing() as conn:
                stuck = kb.create_task(conn, title="Stuck", body="Goal: x", assignee=None, initial_status="running")
                with kb.write_txn(conn):
                    conn.execute("UPDATE task_events SET created_at = ? WHERE task_id = ?", (self.clock.now - 7200, stuck))
                    conn.execute("UPDATE tasks SET created_at = ? WHERE id = ?", (self.clock.now - 7200, stuck))
            self.look(60)
            with kbc.connect_closing() as conn:
                kb.complete_task(conn, self.filed(f"omh-steward:wip:card:{stuck}:")[0]["id"], summary="waiting")
                with kb.write_txn(conn):
                    conn.execute(
                        "INSERT INTO task_events (task_id, kind, payload, created_at) VALUES (?, 'edited', '{}', ?)",
                        (stuck, self.clock.now - 7000),
                    )
            self.look(3600)
            self.assertEqual(len(self.filed(f"omh-steward:wip:card:{stuck}:")), 1)

        def test_a_just_closed_card_waits_a_day_before_its_pr_is_chased(self) -> None:
            with kbc.connect_closing() as conn:
                card = kb.create_task(conn, title="Fix", body="Goal: x", assignee="default", initial_status="running")
                kb.complete_task(conn, card, summary="https://github.com/acme/app/pull/7 opened, CI failed.")
                with kb.write_txn(conn):
                    conn.execute("UPDATE tasks SET completed_at = ? WHERE id = ?", (self.clock.now - 60, card))
            self.look()
            self.assertEqual(self.filed("omh-steward:wip:pr:acme/app#7:"), [])
            self.look(stewardship_wip.DAY)
            self.assertEqual(len(self.filed("omh-steward:wip:pr:acme/app#7:")), 1)

        def test_long_tool_turn_and_compacted_todo_deferral(self) -> None:
            self.session("long-turn", "desktop", title="Long turn", idle=2 * stewardship_wip.DAY)
            self.add_msg("long-turn", "user", "Rebuild the index")
            for n in range(30):
                self.add_msg("long-turn", "tool", f"step {n}")
            self.add_msg("long-turn", "assistant", "Next step: run the index check.")
            self.look()
            self.assertEqual(len(self.filed("omh-steward:wip:session:long-turn:")), 1)
            omh_home = Path(os.environ["OMH_HOME"])
            record = todo_store.todo_path(omh_home, "parent-plan")
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text(
                json.dumps({
                    "schema_version": todo_store.TODO_SCHEMA_VERSION,
                    "session_ref": "parent-plan",
                    "deferred_reason": "next sprint",
                    "items": [{"text": "x", "state": "pending"}],
                }),
                encoding="utf-8",
            )
            with mock.patch.object(
                todo_store, "todo_session_lineage", lambda ref, hermes_home=None: [ref, "parent-plan"]
            ):
                self.assertEqual(stewardship_wip._omh_open_todo(omh_home, self.home, "child-plan"), ("", True))

        def test_quiet_hours_and_per_pass_card_limit_apply_to_wip(self) -> None:
            for idx in range(5):
                sid = f"wip-batch-{idx}"
                self.session(sid, "desktop", title=f"Unfinished task {idx}", idle=(2 + idx) * stewardship_wip.DAY)
                self.add_msg(sid, "user", f"Build component {idx}")
                self.add_msg(sid, "assistant", f"Next step: finish verification for component {idx}.")

            # During quiet hours: nothing filed
            config = self.home / "config.yaml"
            at = datetime.fromtimestamp(self.clock.now)
            window = f"{at.hour:02d}:00-{(at.hour + 2) % 24:02d}:00"
            original = config.read_text(encoding="utf-8")
            config.write_text(f'{original}        stewardship_quiet: "{window}"\n', encoding="utf-8")
            self.look()
            self.assertEqual(self.filed("omh-steward:wip:"), [])

            # Outside quiet hours: capped at _NEW_A_LOOK (3), then next pass files the remaining 2 with no duplicates
            config.write_text(original, encoding="utf-8")
            self.look()
            self.assertEqual(len(self.filed("omh-steward:wip:session:")), stewardship._NEW_A_LOOK)
            self.look(60)
            self.assertEqual(len(self.filed("omh-steward:wip:session:")), 5)
            self.look(60)
            self.assertEqual(len(self.filed("omh-steward:wip:session:")), 5)

        def test_existing_detection_keeps_working_alongside_wip(self) -> None:
            self.session("parent-live", "local")
            self.session("sub-stuck", "subagent", age=3000, idle=1200, parent="parent-live")
            self.session("goal-idle", "desktop", idle=3600)
            self.sql("INSERT INTO state_meta VALUES (?, ?)", "goal:goal-idle", json.dumps({"goal": "finish goal", "status": "active"}))
            self.session("wip-extra", "desktop", title="Idle without goal", idle=2 * stewardship_wip.DAY)
            self.add_msg("wip-extra", "user", "Update docs")
            self.add_msg("wip-extra", "assistant", "Next step: run docs check.")
            self.look()
            self.assertEqual(len(self.filed("omh-steward:subagent:")), 1)
            self.assertEqual(len(self.filed("omh-steward:goal:")), 1)
            self.assertEqual(len(self.filed("omh-steward:wip:session:wip-extra:")), 1)


if __name__ == "__main__":
    unittest.main()