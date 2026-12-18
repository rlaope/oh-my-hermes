"""The foreground /sessions inventory uses only synthetic Hermes profile stores."""

from collections.abc import Callable
from concurrent.futures import Future
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _tui_lines import line_text
from test_tui_modes import answer, make_app, type_text
from test_tui_resume_feedback import reply

from omh.tui.app import LOCAL_RESUME_PAGE_LIMIT, LOCAL_RESUME_WAIT_SECONDS
from omh.tui.keys import CHAR, DOWN, ENTER, ESCAPE, TAB, Key, Paste
from omh.tui import profile_sessions
from omh.tui.profile_sessions import Inventory
from omh.tui.session_picker import DELETE, PickerAction, SessionPicker, SessionRow, session_rows
from omh.tui.theme import DEFAULT_THEME
from omh.tui.width import line_width


def create_store(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE sessions (id TEXT PRIMARY KEY, source TEXT, created_source TEXT, chat_id TEXT, title TEXT,
            started_at REAL, last_activity_at REAL, message_count INT, hidden INT, archived INT,
            parent_session_id TEXT, end_reason TEXT, ended_at REAL, model_config TEXT);
        CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, timestamp REAL);
        CREATE INDEX idx_messages_session ON messages (session_id, timestamp);
        CREATE INDEX idx_sessions_parent ON sessions (parent_session_id);
        CREATE TABLE state_meta (key TEXT PRIMARY KEY, value TEXT);
    """)
    return db


def insert(db: sqlite3.Connection, sid: str, title: str, *, source: str = "local", activity: int = 200,
           hidden: bool = False, archived: bool = False, empty: bool = False, parent: str | None = None,
           ended: str | None = None, config: str | None = None, created: str | None = "desktop") -> None:
    db.execute("INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (sid, source, created, sid, title, 100, activity, int(not empty), hidden, archived, parent, ended,
                activity if ended else None, config))
    if not empty:
        db.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, 'user', ?, ?)",
                   (sid, f"{title} fixture message", activity))
    db.commit()


class ProfileSessionsTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = self.enterContext(TemporaryDirectory(dir=Path.cwd(), prefix=".test-profile-sessions-"))
        self.root = Path(temp) / ".hermes"
        self.default = self.root / "state.db"
        self.named = self.root / "profiles" / "night" / "state.db"
        self.env = {"HERMES_HOME": str(self.named.parent)}

    def open_picker(self, *, profile: str = "night", shared: bool = True, current: str = "",
                    command: str = "/sessions", **options):
        app, client = make_app(environ=self.env, **options)
        app.launch_profile = profile
        app.shared_gateway = shared
        app.stored_id = current
        if command == "ctrl+x":
            app._on_input(Key(CHAR, "x", ctrl=True))
        else:
            type_text(app, command)
            app._on_input(Key(ENTER))
        expected = {"limit": 100, "incremental": True} if shared else {"limit": 100}
        self.assertEqual([method for method, _ in client.calls], ["session.list", "session.active_list"])
        self.assertEqual(client.calls[0], ("session.list", expected))
        self.assertIsNotNone(app.profile_read)
        return app, client

    def take_inventory(self, app) -> None:
        app.profile_read[1].result(5)
        app._take_profile_sessions()

    def test_table_highlights_current_in_either_arrival_order(self) -> None:
        from omh.tui.gateway import Response

        with closing(create_store(self.default)) as db:
            insert(db, "current-tip", "Other profile", activity=500)
            insert(db, "ordinary", "Newest ordinary", activity=600)
        with closing(create_store(self.named)) as db:
            insert(db, "night-new", "Newer night chat", activity=300)
            insert(db, "current-tip", "Current local chat", activity=200)
        for command in ("/sessions", "/resume", "ctrl+x"):
            for local_first in (True, False):
                with self.subTest(command=command, local_first=local_first):
                    app, client = self.open_picker(command=command, current="current-tip")
                    picker = app.picker
                    if local_first:
                        self.take_inventory(app)
                        selected = picker.selected()
                        self.assertEqual((selected.profile, selected.label, selected.id, selected.read_only),
                                         ("night", "Current local chat", "", True))
                        short = picker.lines(80, DEFAULT_THEME, 3, 700)
                        self.assertTrue(any(line_text(line).startswith("❯ ● Current local chat") for line in short))
                        self.assertEqual([method for method, _ in client.calls],
                                         ["session.list", "session.active_list", "session.active_list"])
                    reply(app, client, {"sessions": [
                        {"id": "current-root", "resolved_id": "current-tip", "title": "Current chat", "activity_at": 100},
                    ]})
                    self.assertEqual(picker.selected().id, "current-root")
                    if not local_first:
                        self.take_inventory(app)
                    self.assertEqual([row.label for row in picker.visible()], [
                        "Newest ordinary", "Other profile", "Current chat", "Newer night chat",
                    ])
                    selected = picker.selected()
                    self.assertEqual((selected.profile, selected.id, selected.local, selected.read_only),
                                     ("night", "current-root", None, False))
                    short = picker.lines(80, DEFAULT_THEME, 3, 700)
                    self.assertTrue(any(line_text(line).startswith("❯ ● Current chat") for line in short))

                    # A newer waiting block stays ahead of the current row's block, even with a fresher ordinary row.
                    app._on_response(Response(2, {"sessions": [{"id": "current-tip", "status": "waiting"},
                                                               {"id": "night-new", "status": "waiting"}]}, None))
                    app._on_response(Response(3, {"sessions": [{"id": "current-tip", "status": "waiting"}]}, None))
                    self.assertEqual([row.label for row in picker.visible()], [
                        "Other profile", "Current chat", "Newer night chat", "Newest ordinary",
                    ])
                    self.assertEqual(picker.selected().id, "current-root")
                    self.assertEqual((app.sid, app.stored_id), ("live-1", "current-tip"))
                    self.assertEqual([method for method, _ in client.calls],
                                     ["session.list", "session.active_list", "session.active_list"])

    def test_arrival_keeps_the_highlighted_row_and_frames_the_filter_row_like_the_composer(self) -> None:
        # The selected session must already exist in the gateway profile before its reply.
        with closing(create_store(self.named)) as db:
            for number in range(12):
                insert(db, f"chat-{number}", f"Chat {number}", activity=500 - number)
        app, client = self.open_picker(current="chat-7", command="/sessions")
        picker = app.picker
        self.take_inventory(app)

        def drawn() -> list[str]:
            return [line_text(line) for line in picker.lines(80, DEFAULT_THEME, 12, 700)]

        waiting = drawn()
        waiting_caret = picker.caret
        reply(app, client, {"sessions": [{"id": "chat-7", "title": "Chat 7", "activity_at": 493}]})
        settled = drawn()
        frame = lambda lines: [index for index, text in enumerate(lines) if text.startswith((" Sessions", " ──", "──"))]
        self.assertEqual(len(settled), len(waiting))  # the frame keeps its height and its rows as the status clears
        self.assertEqual(frame(settled), frame(waiting))
        def selected_row(lines: list[str]) -> int:
            return next(i for i, row in enumerate(lines) if row.startswith("❯ ") and "Chat 7" in row)

        self.assertEqual(selected_row(settled), selected_row(waiting))
        self.assertEqual(picker.caret, waiting_caret)
        self.assertEqual(picker.caret[0], len(settled) - 2)
        self.assertIn("Chat 7", next(text for text in settled if text.startswith("❯ ")))
        self.assertEqual(settled[-3], "─" * 80)  # the composer's own rules, full width, over and under the filter row
        self.assertEqual(settled[-1], "─" * 80)
        self.assertEqual(settled[-2], "❯ type to filter")

    def test_local_current_requires_a_match_in_the_known_gateway_profile(self) -> None:
        with closing(create_store(self.default)) as db:
            insert(db, "current", "Other profile", activity=200)
            insert(db, "recent", "Newest chat", activity=500)
        with closing(create_store(self.named)) as db:
            insert(db, "night-chat", "Night chat", activity=300)
        for profile, current in (("night", "current"), ("", "current"), ("default", "")):
            with self.subTest(profile=profile, current=current):
                app, _ = self.open_picker(profile=profile, current=current)
                self.take_inventory(app)
                self.assertEqual(app.picker.selected().label, "Newest chat")
                lines = app.picker.lines(80, DEFAULT_THEME, 10, 700)
                self.assertFalse(any("●" in line_text(line) for line in lines))

    def test_late_current_does_not_replace_manual_selection(self) -> None:
        with closing(create_store(self.named)) as db:
            insert(db, "first", "First chat", activity=400)
            insert(db, "second", "Second chat", activity=300)
        for event, expected in ((Key(DOWN), "Second chat"), (Paste("chat"), "First chat"),
                                (Key(TAB, shift=True), "First chat"), (Key(CHAR, "r", ctrl=True), "First chat")):
            with self.subTest(event=event):
                app, client = self.open_picker(current="current")
                self.take_inventory(app)
                app._on_input(event)
                reply(app, client, {"sessions": [
                    {"id": "current", "title": "Current chat", "activity_at": 100},
                    {"id": "first-owner", "resolved_id": "first"},
                    {"id": "second-owner", "resolved_id": "second"},
                ]})
                selected = app.picker.selected()
                self.assertEqual(selected.label, expected)
                self.assertIsNone(selected.local)

    def test_all_profiles_scope_navigation_paging_and_read_only_history(self) -> None:
        with closing(create_store(self.default)) as db:
            insert(db, "local-duplicate", "Needle default", activity=400)
        with closing(create_store(self.named)) as db:
            insert(db, "local-duplicate", "Needle night", activity=300)
            insert(db, "local-ungranted", "Needle ungranted open session", activity=250)
        app, client = self.open_picker()
        reply(app, client, {"sessions": [{"id": "local-duplicate", "title": "Needle gateway"}], "next_page": "older"})
        self.take_inventory(app)
        picker = app.picker
        self.assertEqual([(row.profile, row.label, row.read_only) for row in picker.visible()], [
            ("default", "Needle default", True), ("night", "Needle gateway", False),
            ("night", "Needle ungranted open session", True),
        ])
        for width, height in ((80, 24), (120, 40), (32, 8)):
            lines = picker.lines(width, DEFAULT_THEME, min(height, 10), 450)
            self.assertTrue(all(line_width(line) <= width for line in lines))
            self.assertIn("All local profiles", line_text(lines[0]))
            if width >= 80:
                self.assertNotIn("Profile", line_text(lines[1]))  # each bot is a block under its own heading
                self.assertIn("Last active", line_text(lines[1]))
                self.assertIn("Enter switches", picker.keys()[0])  # local scan did not steal the highlight

        type_text(app, "needle")
        app._take_input(b"\t")
        self.assertEqual((picker.scoped_profile, picker.query), ("default", "needle"))
        self.assertIn("Enter opens read-only history", picker.keys()[0])
        headers = picker.lines(80, DEFAULT_THEME, 10, 450)
        self.assertIn("Sessions · default", line_text(headers[0]))
        self.assertNotIn("Profile", line_text(headers[1]))
        app._take_input(b"\x1b[Z")
        self.assertEqual((picker.scoped_profile, picker.query), ("", "needle"))
        app._take_input(b"\x1b[Z")
        self.assertEqual((picker.scoped_profile, picker.query), ("night", "needle"))
        self.assertIn("Enter switches", picker.keys()[0])

        app._on_input(Key(CHAR, "g", ctrl=True))
        self.assertEqual(client.calls[-1], ("session.list", {"page": "older"}))
        reply(app, client, {"sessions": [{"id": "older-grant", "title": "Needle old", "started_at": 1}]})
        self.assertEqual(picker.selected().id, "local-duplicate")
        self.assertEqual(picker.query, "needle")
        app._take_input(b"\x1b[B")
        self.assertEqual(picker.selected().label, "Needle ungranted open session")
        for char in "rdd":
            app._on_input(Key(CHAR, char, ctrl=True))
        app._on_input(Key(ENTER))
        self.assertIsNotNone(app.profile_history)
        app.profile_history[2].result(5)
        app._take_profile_sessions()
        self.assertEqual([method for method, _ in client.calls],
                         ["session.list", "session.active_list", "session.active_list", "session.list"])
        self.assertEqual(client.calls[2], ("session.active_list", {"profile": "default"}))
        self.assertEqual(app.sid, "live-1")
        self.assertIn("Needle ungranted open session fixture message", "\n".join(map(line_text, app.pager.lines)))

    def test_large_table_reuses_search_until_scope_or_rows_change(self) -> None:
        rows = [SessionRow(f"session-{n}", "Routing notes", "", n, 1, profile="night" if n % 2 else "default")
                for n in range(10_000)]
        picker = SessionPicker(rows, current="", profiles=("default", "night"), query="rtn")
        self.assertEqual(len(picker.visible()), 10_000)  # non-contiguous match
        with patch("omh.tui.session_picker._matches", side_effect=AssertionError("repeated filter")):
            picker.handle_key(Key(DOWN))
            picker.lines(80, DEFAULT_THEME, 20, 12_000)
            self.assertIn("Enter switches", picker.keys()[0])
        picker.handle_key(Key(TAB))
        self.assertEqual((len(picker.visible()), picker.query), (5000, "rtn"))
        picker.renamed("session-0", "Unrelated")
        self.assertEqual(len(picker.visible()), 4999)
        picker.deleted("session-2")
        self.assertEqual(len(picker.visible()), 4998)
        picker.add_older([SessionRow("older", "Routing notes", "", 0, 1, profile="default")], "")
        self.assertEqual(len(picker.visible()), 4999)

    def test_failed_background_inventory_keeps_gateway_results(self) -> None:
        with patch.object(Inventory, "read", side_effect=RuntimeError("synthetic worker failure")):
            app, client = self.open_picker()
            with self.assertRaises(RuntimeError):
                app.profile_read[1].result(5)
        app._take_profile_sessions()
        reply(app, client, {"sessions": [{"id": "granted", "title": "Gateway result"}]})
        self.assertIsNone(app.profile_read)
        self.assertTrue(app.picker.partial)
        self.assertEqual([row.label for row in app.picker.visible()], ["Gateway result"])

    def test_filters_noise_hidden_archived_and_empty_and_revalidates_handle(self) -> None:
        with closing(create_store(self.default)) as db:
            insert(db, "local-real", "Real")
            insert(db, "local-cron", "Noise", source="cron")
            insert(db, "local-delegate", "Delegate", config='{"_delegate_from":"local-real"}')
            insert(db, "local-empty", "Empty", empty=True)
            insert(db, "local-hidden", "Hidden", hidden=True)
            insert(db, "local-archived", "Archived", archived=True)
            db.execute("UPDATE sessions SET message_count=9 WHERE id='local-empty'")
            db.commit()
        self.named.parent.mkdir(parents=True)
        self.named.write_text("unreadable synthetic database", encoding="utf-8")
        (self.named.parent / "gateway.parked").touch()
        tombstone = self.root / "profiles" / ".deleted" / "gone"
        tombstone.parent.mkdir()
        tombstone.touch()
        ghost = self.root / "profiles" / "gone"
        ghost.mkdir()
        (ghost / "config.yaml").touch()
        app, client = self.open_picker(profile="")  # HERMES_HOME is named, but the owner did not identify itself
        self.take_inventory(app)
        reply(app, client, {"sessions": [{"id": "local-real", "title": "Unknown gateway"}]})
        self.assertEqual([(row.profile, row.label) for row in app.picker.visible()], [
            ("default", "Real"), ("", "Unknown gateway"),
        ])
        self.assertEqual(app.picker.profiles, ("default", "night"))
        self.assertIn("night: session store unavailable", app.picker.inventory_status)
        self.assertIn("Partial", line_text(app.picker.lines(32, DEFAULT_THEME, 3, 450)[0]))
        self.assertIn("Partial", app.picker.keys()[-1])
        inventory = app.profile_inventory
        self.assertIn("problem", inventory.transcript(self.env, "local-real"))
        with closing(sqlite3.connect(self.default)) as db:
            db.execute("UPDATE sessions SET hidden=1 WHERE id='local-real'")
            db.commit()
        self.assertIn("no longer available", inventory.transcript(self.env, inventory.rows[0].local)["problem"])

    def test_unknown_source_is_not_background_noise(self) -> None:
        with closing(create_store(self.default)) as db:
            insert(db, "local-unknown", "Unknown source", created=None)
            db.execute("UPDATE sessions SET source=NULL WHERE id='local-unknown'")
            db.commit()
        inventory = Inventory.read(self.env)
        self.assertEqual(inventory.problems, [])
        self.assertEqual([(row.label, row.source) for row in inventory.rows], [("Unknown source", "")])
        self.assertIn("rows", inventory.transcript(self.env, inventory.rows[0].local))

    def test_table_highlight_follows_selection_across_columns(self) -> None:
        rows = [
            SessionRow("busy", "Working", "", 400, 2, source="web", profile="night", running=True),
            SessionRow("idle", "Idle", "", 300, 1, source="cli", profile="night"),
        ]
        chooser = SessionPicker(rows, current="", profiles=("night",))
        for scope in ("", "night"):
            self.assertEqual(chooser.scoped_profile, scope)
            for width in (32, 40, 80, 120):
                with self.subTest(scope=scope, width=width):
                    drawn = chooser.lines(width, DEFAULT_THEME, 12, 450)
                    selected = next(line for line in drawn if "Working" in line_text(line))
                    other = next(line for line in drawn if "Idle" in line_text(line))
                    self.assertIn("running", line_text(selected))
                    self.assertEqual("web" in line_text(selected), width >= 52 or (bool(scope) and width >= 39))
                    self.assertEqual({span.style for span in selected}, {DEFAULT_THEME.menu_current})
                    self.assertEqual(next(span.style for span in other if "ago" in span.text), DEFAULT_THEME.muted)
                    self.assertTrue(all(line_width(line) <= width for line in drawn))
            chooser.handle_key(Key(TAB))
        chooser.handle_key(Key(DOWN))
        drawn = chooser.lines(80, DEFAULT_THEME, 12, 450)
        selected = next(line for line in drawn if "Idle" in line_text(line))
        other = next(line for line in drawn if "Working" in line_text(line))
        self.assertEqual({span.style for span in selected}, {DEFAULT_THEME.menu_current})
        self.assertEqual(next(span.style for span in other if span.text.strip() == "running"), DEFAULT_THEME.running)

    def test_gateway_running_hint_does_not_claim_another_viewer(self) -> None:
        app, client = self.open_picker()
        reply(app, client, {"sessions": [
            {"id": "busy-turn", "title": "Working", "running": True},
            {"id": "idle-turn", "title": "Idle", "running": False},
        ]})
        self.assertTrue(app.picker.rows[0].running)
        self.assertFalse(app.picker.rows[1].running)
        drawn = app.picker.lines(100, DEFAULT_THEME, 12, 450)
        busy = next(line for line in drawn if "Working" in line_text(line))
        self.assertEqual(line_text(busy).split()[-1], "running")  # in Last active, not glued to the title
        self.assertEqual({span.style for span in busy}, {DEFAULT_THEME.menu_current})
        self.assertIn("Turn running", app.picker.keys()[0])
        app.picker.handle_key(Key(DOWN))
        self.assertNotIn("Turn running", app.picker.keys()[0])
        self.assertNotIn("turn running", "\n".join(map(line_text, app.picker.lines(100, DEFAULT_THEME, 12, 450))))
        self.assertTrue(app.picker.rows[0].resumable)  # a running turn is not a second-viewer authorization verdict

    def test_running_status_survives_an_older_gateway_lineage_page(self) -> None:
        picker = SessionPicker([], current="", profiles=("night",))
        picker.add_older(session_rows({"sessions": [{"id": "root", "running": True}]}, profile="night"), "token")
        picker.add_older(session_rows({"sessions": [{"id": "tip", "resolved_id": "root", "running": False}]},
                                      profile="night"), "")
        self.assertEqual(len(picker.rows), 1)
        self.assertTrue(picker.rows[0].running)
        self.assertIn("Turn running", picker.keys()[0])

    def test_busy_hint_does_not_change_read_only_local_history(self) -> None:
        handle = object()
        row = SessionRow("", "Other client", "", 100, 1, profile="night", local=handle)
        picker = SessionPicker([row], current="", profiles=("night",))
        self.assertTrue(picker.selected().read_only)
        self.assertNotIn("Turn running", picker.keys()[0])
        self.assertIn("Enter opens read-only history", picker.keys()[0])

    def test_latest_message_wins_over_a_stale_activity_heartbeat(self) -> None:
        with closing(create_store(self.default)) as db:
            insert(db, "old-heartbeat", "Most recent message", activity=200)
            insert(db, "new-heartbeat", "Newer heartbeat", activity=300)
            db.execute("UPDATE messages SET timestamp=400 WHERE session_id='old-heartbeat'")
            db.commit()
        self.assertEqual([(row.label, row.activity_at) for row in Inventory.read(self.env).rows], [
            ("Most recent message", 400), ("Newer heartbeat", 300),
        ])

    def test_idle_wal_untouched_and_live_wal_commits_visible(self) -> None:
        with closing(create_store(self.default)) as db:
            insert(db, "root", "Root", ended="compression")
            insert(db, "tip", "Tip", parent="root", activity=300)
            insert(db, "branch", "Branch", parent="root", config='{"_branched_from":"root"}', activity=400)
        before = self.default.read_bytes()
        idle = Inventory.read(self.env)
        self.assertEqual([row.label for row in idle.rows], ["Branch", "Tip"])
        self.assertEqual(idle.rows[1].lineage, frozenset({"tip", "root"}))
        self.assertIn("rows", idle.transcript(self.env, idle.rows[1].local))
        self.assertEqual(list(self.root.glob("state.db*")), [self.default])
        self.assertEqual(self.default.read_bytes(), before)
        with closing(sqlite3.connect(self.default)) as writer:
            writer.execute("PRAGMA wal_autocheckpoint=0")
            insert(writer, "local-wal", "In WAL", activity=500)
            wal = self.default.with_name("state.db-wal")
            wal_bytes = wal.read_bytes()
            self.assertEqual(self.default.read_bytes(), before)
            live = Inventory.read(self.env)
            self.assertEqual(live.rows[0].label, "In WAL")
            self.assertEqual(live.transcript(self.env, live.rows[0].local)["rows"][0]["text"], "In WAL fixture message")
            self.assertEqual(wal.read_bytes(), wal_bytes)
            self.assertEqual(self.default.read_bytes(), before)

    def test_enter_before_gateway_list_arrives_resumes_when_authorized(self) -> None:
        with closing(create_store(self.named)) as db:
            insert(db, "local-open", "Locally open")
        app, client = self.open_picker(current="current")
        self.take_inventory(app)
        self.assertIn("Enter checks for resume", app.picker.keys()[0])
        app._on_input(Key(ENTER))
        self.assertEqual([method for method, _ in client.calls], ["session.list", "session.active_list"])
        self.assertIsNone(app.profile_history)
        reply(app, client, {"sessions": [{"id": "current"}, {"id": "local-open"}]})
        self.assertEqual(client.calls[-1], ("session.resume", {"session_id": "local-open", "cols": 80}))
        self.assertEqual(app.sid, "live-1")
        answer(app, client, {"session_id": "live-2", "stored_session_id": "local-open", "messages": []})
        self.assertEqual((app.sid, app.stored_id), ("live-2", "local-open"))
        self.assertIsNone(app.pager)

    def test_enter_opens_local_history_when_gateway_lookup_stalls(self) -> None:
        with closing(create_store(self.named)) as db:
            insert(db, "local-open", "Locally open")
        for first_page in (False, True):
            with self.subTest(first_page=first_page):
                now = 100.0
                app, client = self.open_picker(clock=lambda: now)
                self.take_inventory(app)
                if not first_page:
                    reply(app, client, {"sessions": [], "next_page": "older"})
                app._on_input(Key(ENTER))
                self.assertIsNone(app.profile_history)
                if not first_page:
                    now += 1
                    reply(app, client, {"sessions": [], "next_page": "later"})
                now = 100 + LOCAL_RESUME_WAIT_SECONDS - 0.1
                self.assertLessEqual(app._read_timeout(), 0.101)
                app._take_profile_sessions()
                self.assertIsNone(app.profile_history)
                now = 100 + LOCAL_RESUME_WAIT_SECONDS
                # Hold the transcript read: a fast runner finishes it inside this same call, which would open the
                # pager before the late reply below could arrive.
                held: list[tuple[Future, Callable[[], object]]] = []

                def hold(read, _wake):
                    future: Future = Future()
                    held.append((future, read))
                    return future

                with patch.object(profile_sessions, "background", hold):
                    app._take_profile_sessions()
                self.assertIsNotNone(app.profile_history, "Enter must not wait on a slow Hermes list")
                # A late reply can enrich the selected row but cannot switch or interrupt the history read.
                reply(app, client, {"sessions": [{"id": "local-open"}]})
                [(future, read)] = held
                future.set_result(read())
                app._take_profile_sessions()
                self.assertIn("Locally open fixture message", "\n".join(map(line_text, app.pager.lines)))
                self.assertEqual([method for method, _ in client.calls if method != "session.active_list"],
                                 ["session.list"] * (1 if first_page else 3))
                self.assertEqual(app.sid, "live-1")

    def test_stdio_gateway_omits_incremental_flag(self) -> None:
        self.open_picker(shared=False)

    def test_empty_incremental_page_points_to_older_history(self) -> None:
        picker = SessionPicker([], current="cur", profiles=())  # the `/sessions` picker, which sends `incremental`
        picker.add_older([], "older")
        text = "\n".join(map(line_text, picker.lines(80, DEFAULT_THEME, 10, 450)))
        self.assertIn("Ctrl+G loads older", text)
        self.assertNotIn("No sessions in this view", text)
        picker.add_older([], "")
        text = "\n".join(map(line_text, picker.lines(80, DEFAULT_THEME, 10, 450)))
        self.assertIn("No sessions in this view", text)

    def test_enter_loads_older_pages_and_uses_gateway_lineage(self) -> None:
        with closing(create_store(self.named)) as db:
            insert(db, "local-tip", "Selected session")
        for read_only in (False, True):
            with self.subTest(read_only=read_only):
                app, client = self.open_picker()
                self.take_inventory(app)
                reply(app, client, {"sessions": [], "next_page": "older"})
                app._on_input(Key(ENTER))
                self.assertEqual(client.calls[-1], ("session.list", {"page": "older"}))
                reply(app, client, {"sessions": [{"id": "unrelated", "title": "Selected session"}], "next_page": "last"})
                self.assertEqual(client.calls[-1], ("session.list", {"page": "last"}))
                reply(app, client, {"sessions": [{"id": "local-owner", "resolved_id": "local-tip",
                                                  "owner_runtime": "other" if read_only else ""}]})
                method, params = client.calls[-1]
                self.assertEqual(method, "session.transcript" if read_only else "session.resume")
                self.assertEqual(params["session_id"], "local-owner")

    def test_enter_bounds_the_gateway_search_then_shows_local_history(self) -> None:
        with closing(create_store(self.named)) as db:
            insert(db, "local-open", "Locally open")
        app, client = self.open_picker()
        self.take_inventory(app)
        reply(app, client, {"sessions": [], "next_page": "0"})
        app._on_input(Key(ENTER))
        for page in range(LOCAL_RESUME_PAGE_LIMIT):
            self.assertEqual(client.calls[-1], ("session.list", {"page": str(page)}))
            reply(app, client, {"sessions": [], "next_page": str(page + 1)})
        self.assertEqual(len(client.calls), LOCAL_RESUME_PAGE_LIMIT + 2)
        self.assertEqual(client.calls[1][0], "session.active_list")
        self.assertTrue(all(method == "session.list" for method, _ in (client.calls[0], *client.calls[2:])))
        app.profile_history[2].result(5)
        app._take_profile_sessions()
        self.assertEqual(app.sid, "live-1")
        self.assertIn("Locally open fixture message", "\n".join(map(line_text, app.pager.lines)))

    def test_enter_on_another_profile_does_not_check_the_connected_gateway(self) -> None:
        with closing(create_store(self.default)) as db:
            insert(db, "same-id", "Default session")
        app, client = self.open_picker()
        self.take_inventory(app)
        app._on_input(Key(ENTER))
        reply(app, client, {"sessions": [{"id": "same-id"}], "next_page": "older"})
        self.assertEqual([method for method, _ in client.calls],
                         ["session.list", "session.active_list", "session.active_list"])
        self.assertEqual(client.calls[2], ("session.active_list", {"profile": "default"}))
        app.profile_history[2].result(5)
        app._take_profile_sessions()
        self.assertIn("Default session fixture message", "\n".join(map(line_text, app.pager.lines)))

    def test_late_gateway_page_does_not_resume_after_selection_is_cancelled(self) -> None:
        with closing(create_store(self.named)) as db:
            insert(db, "local-open", "Locally open", activity=300)
            insert(db, "other", "Another local session")
        for key in (ESCAPE, DOWN):
            with self.subTest(key=key):
                app, client = self.open_picker()
                self.take_inventory(app)
                reply(app, client, {"sessions": [], "next_page": "older"})
                app._on_input(Key(ENTER))
                app._on_input(Key(key))
                reply(app, client, {"sessions": [{"id": "local-open"}]})
                self.assertEqual([method for method, _ in client.calls],
                                 ["session.list", "session.active_list", "session.list"])
                self.assertIsNone(app.pager)
                if key == ESCAPE:
                    self.assertIsNone(app.picker)
                else:
                    self.assertEqual(app.picker.selected().label, "Another local session")

    def test_stale_picker_actions_do_not_delete_current_or_cover_another_pager(self) -> None:
        with closing(create_store(self.named)) as db:
            insert(db, "local-open", "Locally open")
        app, client = self.open_picker()
        self.take_inventory(app)
        reply(app, client, {"sessions": [{"id": "current"}]})
        app.stored_id = "current"
        app._edit_session(app.picker, PickerAction(DELETE, "current"))
        self.assertEqual([method for method, _ in client.calls], ["session.list", "session.active_list"])
        app._on_input(Key(ENTER))
        app._open_pager("Another view", [])
        other = app.pager
        app.profile_history[2].result(5)
        app._take_profile_sessions()
        self.assertIs(app.pager, other)
        app._settle_lost_calls()
        self.assertIsNone(app.picker)

    def test_reset_plus_compression_and_later_gateway_alias_collapse_once(self) -> None:
        with closing(create_store(self.named)) as db:
            insert(db, "created", "Created", ended="session_reset")
            insert(db, "reset", "Reset", parent="created", ended="compression", activity=300)
            insert(db, "tip", "Tip", parent="reset", activity=400)
            db.execute("UPDATE sessions SET chat_id='created' WHERE id='reset'")
            db.execute("INSERT INTO state_meta VALUES ('gateway.local_policy.v1:created', ?)",
                       ('{"session_id":"created","lineage":["created","reset"]}',))
            db.commit()
        app, client = self.open_picker()
        self.take_inventory(app)
        self.assertEqual([row.label for row in app.picker.rows], ["Tip"])
        reply(app, client, {"sessions": [{"id": "created"}], "next_page": "old"})
        app._on_input(Key(CHAR, "g", ctrl=True))
        reply(app, client, {"sessions": [{"id": "tip", "owner_runtime": "other", "resumable": False}]})
        self.assertEqual([(row.id, row.label, row.read_only) for row in app.picker.rows], [("created", "Tip", True)])
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls[-1], ("session.transcript", {"session_id": "created", "order": "latest", "limit": 500}))

    def test_confirmed_delete_removes_row_folded_into_an_alias_while_in_flight(self) -> None:
        picker = SessionPicker([], current="", profiles=("night",))
        rows = session_rows({"sessions": [{"id": "first"}, {"id": "target"}]}, profile="night")
        picker.add_older(rows, "older")
        picker.handle_key(Key(DOWN))
        picker.handle_key(Key(CHAR, "d", ctrl=True))
        action = picker.handle_key(Key(CHAR, "d", ctrl=True))
        self.assertEqual(action, PickerAction(DELETE, "target"))
        picker.asked(action)

        bridge = session_rows({"sessions": [{"id": "bridge", "_lineage_ids": ["first", "target"]}]}, profile="night")
        picker.add_older(bridge, "older-still")
        self.assertEqual([row.id for row in picker.visible()], ["first"])
        self.assertTrue(picker.deleted("target"))
        picker.add_older(rows + bridge, "")
        lines = picker.lines(80, DEFAULT_THEME, 10, 450)
        self.assertIn("No sessions in this view", "\n".join(map(line_text, lines)))

    def test_incomplete_sidecars_are_reported_without_creating_a_pair(self) -> None:
        with closing(create_store(self.default)) as db:
            insert(db, "local-real", "Real")
        before = self.default.read_bytes()
        sidecar = self.default.with_name("state.db-shm")
        sidecar.write_bytes(b"synthetic orphan")
        snapshot = Inventory.read(self.env)
        self.assertEqual(snapshot.problems, ["default: session store unavailable"])
        self.assertEqual(snapshot.rows, [])
        self.assertEqual(set(self.root.glob("state.db*")), {self.default, sidecar})
        self.assertEqual(self.default.read_bytes(), before)
        self.assertEqual(sidecar.read_bytes(), b"synthetic orphan")

    def test_all_profiles_is_one_block_per_bot_in_its_board_colour(self) -> None:
        from omh.tui.bot_board import _avatar_style
        from omh.tui.theme import profile_style

        def row(sid: str, profile: str, activity: int) -> SessionRow:
            return SessionRow(sid, f"{profile} {sid}", "", activity, 1, activity, profile=profile,
                              lineage=frozenset({sid}), local=object(), resumable=False)

        picker = SessionPicker([], current="", profiles=())
        # activity interleaves the two bots; the table must not
        picker.add_local(["kami", "friren"], [row("a", "kami", 500), row("b", "friren", 400), row("c", "kami", 300),
                                              row("d", "friren", 200)])
        self.assertEqual([r.id for r in picker.visible()], ["a", "c", "b", "d"])
        lines = picker.lines(100, DEFAULT_THEME, 16, 600)
        texts = [line_text(line).strip() for line in lines]
        kami, friren = texts.index("kami  2 sessions"), texts.index("friren  2 sessions")
        self.assertLess(kami, friren)
        self.assertEqual(texts[friren - 1], "")  # a blank row sets one bot's block off from the next
        for name, at in (("kami", kami), ("friren", friren)):
            span = next(span for span in lines[at] if span.text == name)
            self.assertEqual(span.style.fg, profile_style(name, DEFAULT_THEME).fg)
            self.assertEqual(span.style.fg, _avatar_style(name, DEFAULT_THEME).fg)  # the bot board's face colour
        # one bot's scope is the plain list: no headings, no blank rows
        picker.handle_key(Key(TAB))
        scoped = [line_text(line).strip() for line in picker.lines(100, DEFAULT_THEME, 16, 600)]
        self.assertNotIn("kami  2 sessions", scoped)
        self.assertNotIn("", scoped[3:-2])

    def test_the_tuis_own_runtime_profile_is_no_bot_here_either(self) -> None:
        from omh.skin_pack import TUI_PROFILE
        from omh.tui.profile_sessions import _homes

        for name in ("night", TUI_PROFILE):
            with closing(create_store(self.root / "profiles" / name / "state.db")) as db:
                insert(db, f"{name}-1", f"{name} chat")
        names = [name for name, _ in _homes(self.env)]
        self.assertIn("night", names)
        self.assertNotIn(TUI_PROFILE, names)
        self.assertNotIn(TUI_PROFILE, Inventory.read(self.env).profiles)

    def test_waiting_sessions_render_needs_you_and_sort_before_untagged(self) -> None:
        from omh.tui.gateway import Response
        from omh.tui.session_picker import CURRENT_MARK, active_waiting_ids

        with closing(create_store(self.default)) as db:
            insert(db, "same-id", "Default newer", activity=500)
            insert(db, "default-wait", "Default waiting", activity=100)
        with closing(create_store(self.named)) as db:
            insert(db, "same-id", "Night same id", activity=200)
            insert(db, "night-run", "Night running", activity=450)
        app, client = make_app(environ=self.env)
        app.launch_profile = "night"
        app.shared_gateway = True
        app.stored_id = "cur-1"
        type_text(app, "/sessions")
        app._on_input(Key(ENTER))
        self.assertEqual(client.calls[0][0], "session.list")
        self.assertEqual(client.calls[1], ("session.active_list", {"current_session_id": "cur-1", "profile": "night"}))
        reply(app, client, {"sessions": [
            {"id": "cur-1", "title": "Current chat", "activity_at": 600, "running": True},
            {"id": "night-run", "title": "Night running", "activity_at": 450, "running": True},
            {"id": "same-id", "title": "Night same id", "activity_at": 200},
        ]})
        self.take_inventory(app)
        active_calls = [(i + 1, params) for i, (method, params) in enumerate(client.calls) if method == "session.active_list"]
        self.assertEqual([params for _, params in active_calls], [
            {"current_session_id": "cur-1", "profile": "night"},
            {"current_session_id": "cur-1", "profile": "default"},
        ])
        # `night` reports both `cur-1` and `same-id` waiting; `night-run` is `working` (not `waiting`), so it stays `running`.
        app._on_response(Response(active_calls[0][0], {"sessions": [
            {"id": "cur-1", "status": "waiting"},
            {"id": "night-run", "status": "working"},
            {"id": "alias-wait", "session_key": "same-id", "status": "waiting"},
        ]}, None))
        # `default` reports `default-wait` waiting, NOT `same-id` (same ID in two profiles stays isolated).
        app._on_response(Response(active_calls[1][0], {"sessions": [
            {"id": "default-wait", "status": "waiting"},
            {"id": "same-id", "status": "idle"},
        ]}, None))

        picker = app.picker
        self.assertEqual([(row.profile, row.label, row.needs_you) for row in picker.visible()], [
            ("night", "Current chat", True),       # waiting current session first
            ("night", "Night same id", True),      # night waiting (tagged) ahead of newer running/untagged
            ("default", "Default waiting", True),  # default waiting (tagged) ahead of newer untagged rows
            ("default", "Default newer", False),   # default untagged (activity 500, same id, different profile)
            ("night", "Night running", False),     # night untagged (running, activity 450)
        ])

        # Wide and narrow rendering both show full `needs you` in warning style (including on a waiting current row,
        # while preserving its current marker), `running` otherwise.
        for width in (90, 32):
            lines = picker.lines(width, DEFAULT_THEME, 16, 700)
            rendered = [line_text(line) for line in lines]
            joined = "\n".join(rendered)
            self.assertIn("needs you", joined)
            self.assertIn("running", joined)
            current_line = next(line for line in lines if "Current chat" in line_text(line))
            self.assertIn(CURRENT_MARK, line_text(current_line))
            self.assertIn("needs you", line_text(current_line))
            current_wait_span = next(span for span in current_line if "needs you" in span.text)
            self.assertEqual(current_wait_span.style.fg, DEFAULT_THEME.warn.fg)
            # Tagged non-current row also shows `needs you` in `theme.warn`.
            wait_line = next(line for line in lines if "Default waiting" in line_text(line))
            wait_span = next(span for span in wait_line if "needs you" in span.text)
            self.assertEqual(wait_span.style.fg, DEFAULT_THEME.warn.fg)
        self.assertTrue(any("Needs you" in hint for hint in picker.keys()))

        # `night` is split (2 top, 1 bottom); `default` tagged + untagged sit adjacent as one 2-session block.
        wide_texts = [line_text(line).strip() for line in picker.lines(90, DEFAULT_THEME, 20, 700)]
        self.assertEqual(wide_texts.count("night  2 sessions"), 1)
        self.assertEqual(wide_texts.count("night  1 session"), 1)
        self.assertEqual(wide_texts.count("default  2 sessions"), 1)

        # Explicitly untagged current row follows every tagged row across profiles AND in scope,
        # while retaining current-first and per-profile ordering within untagged.
        picker.set_waiting("night", active_waiting_ids({
            "sessions": [{"id": "cur-1", "status": "working"}, {"id": "same-id", "status": "waiting"}],
        }))
        self.assertEqual([(row.profile, row.label, row.needs_you) for row in picker.visible()], [
            ("night", "Night same id", True),
            ("default", "Default waiting", True),
            ("night", "Current chat", False),
            ("night", "Night running", False),
            ("default", "Default newer", False),
        ])
        untagged_blocks = [line_text(line).strip() for line in picker.lines(90, DEFAULT_THEME, 20, 700)]
        self.assertEqual(untagged_blocks.count("night  1 session"), 1)
        self.assertEqual(untagged_blocks.count("default  1 session"), 2)
        self.assertEqual(untagged_blocks.count("night  2 sessions"), 1)
        current_untagged_line = next(line for line in picker.lines(90, DEFAULT_THEME, 20, 700)
                                     if "Current chat" in line_text(line))
        self.assertIn(CURRENT_MARK, line_text(current_untagged_line))
        self.assertNotIn("needs you", line_text(current_untagged_line))

        # Scoped view (`night`) also puts waiting before untagged current, then other untagged rows.
        app._on_input(Key(TAB, shift=True))
        self.assertEqual(picker.scoped_profile, "night")
        self.assertEqual([(row.profile, row.label, row.needs_you) for row in picker.visible()], [
            ("night", "Night same id", True),
            ("night", "Current chat", False),
            ("night", "Night running", False),
        ])
        app._on_input(Key(TAB))
        self.assertEqual(picker.scoped_profile, "")

        # Later authoritative non-waiting snapshot clears `needs you` and restores normal profile-block order.
        picker.set_waiting("night", active_waiting_ids({"sessions": [{"id": "night-run", "status": "working"}]}))
        picker.set_waiting("default", active_waiting_ids({"sessions": []}))
        self.assertFalse(any(row.needs_you for row in picker.rows))
        self.assertEqual([(row.profile, row.label) for row in picker.visible()], [
            ("night", "Current chat"), ("night", "Night running"), ("night", "Night same id"),
            ("default", "Default newer"), ("default", "Default waiting"),
        ])

    def test_waiting_status_failures_and_stale_picker_callbacks_fail_closed(self) -> None:
        from omh.tui.gateway import Response

        with closing(create_store(self.named)) as db:
            insert(db, "s-1", "Older waiting", activity=100)
        app, client = self.open_picker(profile="night", shared=False)
        # Stdio mode (shared_gateway=False) must not send `profile` param on `session.active_list`.
        self.assertEqual(client.calls[1], ("session.active_list", {}))
        first_picker = app.picker
        first_active_id = 2

        # Unsupported/error response on `session.active_list` fails gracefully without breaking picker or notices.
        reply(app, client, {"sessions": [{"id": "s-1", "title": "Older waiting"}]})
        app._on_response(Response(first_active_id, None, {"code": -32601, "message": "Method not found"}))
        self.assertIs(app.picker, first_picker)
        self.assertEqual(first_picker.gateway_status, "")

        # Deliver an outstanding reply while a different picker is open.
        self.take_inventory(app)
        app._on_input(Key(ESCAPE))
        type_text(app, "/sessions")
        app._on_input(Key(ENTER))
        pending_picker = app.picker
        pending_id = len(client.calls)
        self.assertEqual(client.calls[-1][0], "session.active_list")
        self.take_inventory(app)
        app._on_input(Key(ESCAPE))
        type_text(app, "/sessions")
        app._on_input(Key(ENTER))
        reopened = app.picker
        self.assertIsNot(reopened, pending_picker)
        reply(app, client, {"sessions": [{"id": "s-1", "title": "Older waiting"}]})
        app._on_response(Response(pending_id, {"sessions": [{"id": "s-1", "status": "waiting"}]}, None))
        self.assertFalse(any(row.needs_you for row in reopened.rows))
        self.take_inventory(app)
