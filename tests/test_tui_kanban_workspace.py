"""Tests for /kanban inline workspace: 10k/archive query, board pinning, focus/resume, seams, and 40x12/80x24/120x36 layout."""
from __future__ import annotations

from _assertions import assert_attributes, assert_contains
import shutil
import tempfile
import time
import unicodedata
import unittest
from pathlib import Path
from threading import Event, Thread, Timer, current_thread
from unittest.mock import patch
import sqlite3
from contextlib import closing

from omh.tui.bot_board import _no_connection_open
from omh.tui.gateway import ServerRequest
from omh.tui.gateway_contract import SUBAGENT_START
from omh.tui.kanban_actions import COMMENT, KanbanClient, Action, TASK_ID, Ticket, TicketRef
from omh.tui.kanban_guards import PreconditionPin
from omh.tui.kanban_operations import KanbanOperationsService
from omh.tui.kanban_query import BoardQuery, LENSES, query_board_sqlite, query_tickets_memory
from omh.tui.kanban_ticket import TicketEvidenceReader
from omh.tui.kanban_view import ActionOption, KanbanView
from omh.tui.keys import BUTTON_LEFT, CHAR, DOWN, ENTER, ESCAPE, LEFT, TAB, UP, WHEEL_UP, Key, Mouse, Paste
from omh.tui.panels import HudSnapshot
from omh.tui.prompts import CHOICE_MARK
from omh.tui.style import Span

from fixtures.kanban_full.build_fixture import build_kanban_full_fixture
from test_tui_choice_ui import armed
from test_tui_kanban_actions import (
    BLOCKED,
    READY,
    FixtureBoard,
    drawn,
    key,
    make_app,
    open_board,
    set_hud,
    settled,
    type_text,
)

import _run_temp  # noqa: F401  (private temp directory for this run)


def _open_client_board(app, client, *, size=(80, 24), needs=False):
    app.size = size
    wake = Event()
    app._wake_loop = wake.set
    with patch("omh.tui.kanban_actions.KanbanClient", return_value=client):
        app._kanban("needs" if needs else "")
    view = app.kanban_focus
    assert view is not None
    settled(view, wake)
    return view, wake


class KanbanWorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = Path(tempfile.mkdtemp(prefix="omh-kanban-ws-"))
        cls.fixture_home = cls._tmp / "hermes_home"
        cls.summary = build_kanban_full_fixture(
            cls.fixture_home, total_default_tasks=10_050, archived_count=750, hermes_repo=None
        )

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def _client(self) -> KanbanClient:
        return KanbanClient({"HERMES_KANBAN_HOME": str(self.fixture_home)})

    def test_fractional_task_times_survive_page_boundaries(self) -> None:
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE tasks (id, title, status, assignee, block_kind, claim_lock, worker_pid, "
                       "model_override, provider_override, created_at REAL)")
            db.executemany("INSERT INTO tasks (id, title, status, created_at) VALUES (?, 'Example', 'todo', ?)",
                           [("t-00001", 100.9), ("t-00002", 100.5), ("t-00003", 100.5)])
            cursor = None
            for expected in ("t-00001", "t-00002", "t-00003"):
                db.commit()
                query = BoardQuery(board="default", lens="all", limit=1, cursor=cursor)
                page = query_board_sqlite(db, query, None, TASK_ID, Ticket, TicketRef)
                self.assertEqual([ticket.ref.id for ticket in page.tickets], [expected])
                cursor = page.next_cursor
            self.assertIsNone(cursor)

    def test_10k_search_beyond_500_archive_and_stable_paging(self) -> None:
        client = self._client()
        # First page on default 10,050 active + 750 archived tasks
        t0 = time.perf_counter()
        page1 = client.query(BoardQuery(board="default", lens="all", limit=50))
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertTrue(page1.exact_totals)
        assert_attributes(self, page1, total_matching=9300, board_total=9300, archive_count=750)
        self.assertTrue(page1.has_more)
        self.assertEqual(len(page1.tickets), 50)
        self.assertIsNotNone(page1.next_cursor)
        self.assertLess(elapsed_ms, 500.0, f"10k first page took {elapsed_ms:.1f}ms")

        # Keyset page 2 has no overlap with page 1
        page2 = client.query(BoardQuery(board="default", lens="all", limit=50, cursor=page1.next_cursor))
        self.assertEqual(len(page2.tickets), 50)
        ids1 = {t.ref.id for t in page1.tickets}
        ids2 = {t.ref.id for t in page2.tickets}
        self.assertFalse(ids1 & ids2)

        # Search finds oldest open todo (t-00002) and oldest archived (t-00001) beyond 500 cap
        t1 = time.perf_counter()
        found_open = client.query(BoardQuery(board="default", lens="all", search="t-00002", limit=50))
        search_ms = (time.perf_counter() - t1) * 1000.0
        self.assertEqual([t.ref.id for t in found_open.tickets], ["t-00002"])
        self.assertLess(search_ms, 500.0, f"10k search took {search_ms:.1f}ms")

        found_arch = client.query(BoardQuery(board="default", lens="archive", search="t-00001", limit=50))
        self.assertEqual([t.ref.id for t in found_arch.tickets], ["t-00001"])
        self.assertEqual(found_arch.tickets[0].status, "archived")

        # Archive lens returns 750 archived tickets
        arch_page = client.query(BoardQuery(board="default", lens="archive", limit=50))
        self.assertEqual(arch_page.total_matching, 750)
        self.assertTrue(all(t.status == "archived" for t in arch_page.tickets))

    def test_board_metadata_refuses_partial_json_and_non_boolean_archive(self) -> None:
        from omh.tui.kanban_query import _BOARD_JSON_LIMIT, read_board_info

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            board = root / "kanban" / "boards" / "demo"
            board.mkdir(parents=True)
            meta = board / "board.json"
            for value in ('{"archived":"false"}', '{"archived":true}'.ljust(_BOARD_JSON_LIMIT) + "junk",
                          "[" * 10000 + "]" * 10000):
                with self.subTest(length=len(value)):
                    meta.write_text(value, encoding="utf-8")
                    self.assertFalse(read_board_info(root, "demo", "default").is_archived)
            meta.write_text('{"archived":true}', encoding="utf-8")
            self.assertTrue(read_board_info(root, "demo", "default").is_archived)

    def test_board_discovery_and_local_pinning_leaves_global_current_untouched(self) -> None:
        client = self._client()
        current_file = self.fixture_home / "kanban" / "current"
        before_current = current_file.read_text(encoding="utf-8") if current_file.exists() else None

        boards = client.boards()
        slugs = [b.slug for b in boards]
        assert_contains(self, slugs, "default", "alpha-ops", "beta-release")
        self.assertNotIn("legacy-board", slugs)

        app, _ = make_app()
        view, wake = _open_client_board(app, client)
        self.assertEqual(view.board, "default")

        # Open board picker (`b`), select alpha-ops, pin locally
        key(app, CHAR, "b")
        settled(view, wake)
        self.assertEqual(view.page, "boards")
        menu = drawn(app)
        self.assertTrue(any(line.startswith(f"  {CHOICE_MARK}default (") for line in menu))
        self.assertTrue(any(line.startswith("    alpha-ops (") for line in menu))
        alpha_idx = next(i for i, b in enumerate(view.available_boards) if b.slug == "alpha-ops")
        while view.board_picker_index < alpha_idx:
            key(app, DOWN)
        menu = drawn(app)
        self.assertTrue(any(line.startswith(f"  {CHOICE_MARK}alpha-ops (") for line in menu))
        self.assertTrue(any(line.startswith("    default (") for line in menu))
        key(app, ENTER)
        settled(view, wake)
        assert_attributes(self, view, board="alpha-ops", page="list")
        screen = "\n".join(drawn(app))
        self.assertIn("alpha-ops (pinned)", screen)

        after_current = current_file.read_text(encoding="utf-8") if current_file.exists() else None
        self.assertEqual(before_current, after_current)

    def test_bad_ids_never_consume_page_slots(self) -> None:
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE tasks (id, title, status, assignee, block_kind, claim_lock, worker_pid, "
                       "model_override, provider_override, created_at REAL)")
            db.executemany("INSERT INTO tasks (id, title, status, created_at) VALUES (?, 'Example', 'todo', ?)",
                           [("bad", 4), ("t-00001", 3), (None, 2), ("t-00002", 1)])
            cursor = None
            for expected in ("t-00001", "t-00002"):
                db.commit()
                query = BoardQuery(board="default", lens="all", limit=1, cursor=cursor)
                page = query_board_sqlite(db, query, None, TASK_ID, Ticket, TicketRef)
                self.assertEqual([ticket.ref.id for ticket in page.tickets], [expected])
                assert_attributes(self, page, total_matching=2, board_total=2)
                cursor = page.next_cursor
            self.assertIsNone(cursor)

    def test_lenses_search_and_filter_ui_flow(self) -> None:
        client = self._client()
        app, _ = make_app()
        view, wake = _open_client_board(app, client)

        # Cycle lenses via Tab
        seen_lenses = [view.lens]
        for _ in range(len(LENSES) - 1):
            key(app, TAB)
            settled(view, wake)
            seen_lenses.append(view.lens)
        self.assertEqual(seen_lenses, [k for k, _ in LENSES])

        # Search `/` for t-00001 (archived) from anywhere
        key(app, CHAR, "/")
        self.assertEqual(view.page, "search")
        type_text(app, "t-00001")
        key(app, ENTER)
        settled(view, wake)
        self.assertEqual(view.page, "list")
        self.assertEqual([t.ref.id for t in view.tickets], ["t-00001"])

        # Clear search with empty `/`
        key(app, CHAR, "/")
        view.search_composer.replace(0, len(view.search_composer.text), "")
        key(app, ENTER)
        settled(view, wake)
        self.assertEqual(view.search_query, "")

        # Status filter `f` -> clear `x`
        key(app, CHAR, "f")
        self.assertEqual(view.page, "filters")
        menu = drawn(app)
        self.assertIn(f"  {CHOICE_MARK}(any status)", menu)
        self.assertIn("    blocked", menu)
        key(app, DOWN)
        menu = drawn(app)
        self.assertIn(f"  {CHOICE_MARK}blocked", menu)
        self.assertIn("    (any status)", menu)
        key(app, ENTER)
        settled(view, wake)
        self.assertEqual(view.status_filter, "blocked")
        key(app, CHAR, "f")
        key(app, CHAR, "x")
        settled(view, wake)
        self.assertEqual(view.status_filter, "")

    def test_preemption_suspends_draft_and_requires_explicit_resume(self) -> None:
        app, gateway = make_app()
        client = FixtureBoard()
        view, wake = open_board(app, client, visible=True)
        key(app, CHAR, "a")
        settled(view, wake)
        key(app, ENTER)
        self.assertEqual(view.page, "form")
        type_text(app, "Exact draft")
        view.form.handle(Key(LEFT))
        view.form.pastes["1"] = "pasted-evidence"
        expected_caret = view.form.caret

        # Native approval preempts Kanban without submitting either surface
        app._on_server_request(ServerRequest("srq-99", "approval", {"command": "echo hi"}))
        self.assertIsNone(app.kanban_focus)
        self.assertIs(app.kanban_suspended, view)
        self.assertIsNotNone(app.slot)
        self.assertFalse(client.writes)

        # Answering approval does NOT auto-steal focus back; info line offers /kanban resume
        armed(app)
        key(app, ENTER)
        self.assertIsNone(app.kanban_focus)
        self.assertIs(app.kanban_suspended, view)
        screen = "\n".join(drawn(app))
        self.assertIn("/kanban resume", screen)
        self.assertFalse(gateway.answers == [] and app.kanban_focus is not None)

        # Explicit /kanban resume restores exact board, ticket, action, text, caret, pastes
        app._kanban("resume")
        self.assertIs(app.kanban_focus, view)
        self.assertIsNone(app.kanban_suspended)
        self.assertEqual(view.page, "form")
        self.assertEqual(view.form.text, "Exact draft")
        self.assertEqual(view.form.caret, expected_caret)
        self.assertEqual(view.form.pastes, {"1": "pasted-evidence"})

    def test_chat_and_ticket_drafts_survive_refresh_resize_and_native_approval(self) -> None:
        app, _ = make_app()
        client = FixtureBoard()
        chat = app.composer
        type_text(app, "Unsent chat with evidence")
        app._on_input(Paste("\n".join(["chat attachment"] * 12)))
        chat.handle(Key(LEFT))
        before = chat.text, chat.caret, chat.expanded(), dict(chat.pastes)
        self.assertTrue(before[3])
        view, wake = _open_client_board(app, client)
        target = view.current().ref
        key(app, CHAR, "a")
        settled(view, wake)
        key(app, ENTER)
        type_text(app, "Reply to the original ticket")
        view.form.handle(Key(LEFT))
        draft = view.snapshot_draft()
        self.assertIsNotNone(draft)
        client.tickets.reverse()
        view.request_refresh()
        settled(view, wake)
        app.terminal.screen.resize(12, 40)
        app._take_size()
        drawn(app)
        app._on_server_request(ServerRequest("srq-draft", "approval", {"command": "echo hi"}))
        self.assertIs(app.kanban_suspended, view)
        self.assertIsNone(app.kanban_focus)
        armed(app)
        key(app, ENTER)
        self.assertIsNone(app.kanban_focus)
        app.terminal.screen.resize(24, 80)
        app._take_size()
        app._kanban("resume")
        self.assertIs(app.kanban_focus, view)
        self.assertEqual(view.target().ref, target)
        self.assertEqual(view.snapshot_draft(), draft)
        for _ in range(3):
            key(app, ESCAPE)
        self.assertIsNone(app.kanban_focus)
        self.assertIs(app.composer, chat)
        self.assertEqual((chat.text, chat.caret, chat.expanded(), dict(chat.pastes)), before)
        self.assertFalse(client.writes)

    def test_missing_scope_fields_do_not_broaden_board_queries(self) -> None:
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE tasks (id, title, status, assignee, block_kind, claim_lock, worker_pid, "
                       "model_override, provider_override, created_at REAL)")
            db.execute("INSERT INTO tasks (id, title, status, created_at) VALUES ('t-00001', 'Example', 'todo', 1)")
            db.commit()

            def page(query):
                db.commit()
                return query_board_sqlite(db, query, None, TASK_ID, Ticket, TicketRef)

            tickets = page(BoardQuery(board="default", lens="all")).tickets
            self.assertEqual(len(tickets), 1)
            for scope in ({"project_filter": "a"}, {"tenant_filter": "b"}):
                query = BoardQuery(board="default", lens="all", **scope)
                for result in (page(query), query_tickets_memory(tickets, query)):
                    self.assertFalse(result.tickets)
                    self.assertEqual(result.board_total, 1)
            db.execute("ALTER TABLE tasks ADD COLUMN project_id TEXT DEFAULT 'A'")
            db.execute("ALTER TABLE tasks ADD COLUMN tenant TEXT DEFAULT 'B'")
            self.assertEqual(len(page(BoardQuery(board="default", lens="all", project_filter="a",
                                                tenant_filter="b")).tickets), 1)

    def test_search_finds_equivalent_text_in_any_case_in_the_store_and_in_memory(self) -> None:
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE tasks (id, title, status, assignee, block_kind, claim_lock, worker_pid, "
                       "model_override, provider_override, body, created_at REAL)")
            titles = {"t-00001": unicodedata.normalize("NFC", "한글 Café"), "t-00002": unicodedata.normalize("NFD", "한글 Café"),
                      "t-00003": "100% done", "t-00004": "1000 done"}
            db.executemany("INSERT INTO tasks (id, title, status) VALUES (?, ?, 'todo')", titles.items())
            db.execute("INSERT INTO tasks (id, title, status, body) VALUES ('t-00005', 'body only', 'todo', ?)",
                       (unicodedata.normalize("NFD", "ガイド"),))

            def found(search):
                db.commit()
                query = BoardQuery(board="default", lens="all", search=search)
                return [t.ref.id for t in query_board_sqlite(db, query, None, TASK_ID, Ticket, TicketRef).tickets]

            db.commit()
            every = query_board_sqlite(db, BoardQuery(board="default", lens="all"), None, TASK_ID, Ticket, TicketRef).tickets
            self.assertEqual({t.ref.id: t.title for t in every if t.ref.id in titles}, titles)  # shown as stored
            for form in ("NFC", "NFD"):
                for search in ("한글", "CAFÉ"):
                    with self.subTest(form=form, search=search):
                        typed = unicodedata.normalize(form, search)
                        self.assertEqual(found(typed), ["t-00001", "t-00002"])
                        memory = query_tickets_memory(every, BoardQuery(board="default", lens="all", search=typed))
                        self.assertEqual([t.ref.id for t in memory.tickets], ["t-00001", "t-00002"])
                self.assertEqual(found(unicodedata.normalize(form, "ガイド")), ["t-00005"])
            self.assertEqual(found("0%"), ["t-00003"])  # a wildcard is still literal

    def test_orphaned_target_keeps_draft_and_blocks_submit(self) -> None:
        app, _ = make_app()
        client = FixtureBoard()
        view, wake = open_board(app, client, visible=True)
        key(app, CHAR, "a")
        settled(view, wake)
        key(app, ENTER)
        type_text(app, "Keep this draft")
        view.mark_target_orphaned()
        key(app, ENTER)
        self.assertFalse(client.writes)
        self.assertEqual(view.form.text, "Keep this draft")
        key(app, ESCAPE)
        self.assertEqual(view.page, "list")

    def test_responsive_layout_at_40x12_80x24_and_120x36(self) -> None:
        client = self._client()
        for cols, rows, min_tickets in ((40, 12, 2), (80, 24, 4), (120, 36, 4)):
            with self.subTest(size=(cols, rows)):
                app, _ = make_app(cols=cols, rows=rows)
                app.transcript.add_user("Earlier user turn")
                view, _ = _open_client_board(app, client, size=(cols, rows))
                lines = drawn(app)
                self.assertLessEqual(len(lines), rows)
                ticket_rows = [ln for ln in lines if "[bot]" in ln]
                self.assertGreaterEqual(len(ticket_rows), min_tickets, f"Expected >= {min_tickets} rows at {cols}x{rows}")
                if cols >= 80:
                    self.assertIn("dispatch:", "\n".join(lines))

    def test_small_terminal_suspends_form_without_losing_draft(self) -> None:
        app, _ = make_app()
        client = FixtureBoard()
        view, wake = open_board(app, client, visible=True)
        key(app, CHAR, "a")
        settled(view, wake)
        key(app, ENTER)
        type_text(app, "Draft kept on resize")
        app.size = (18, 12)
        drawn(app)
        key(app, ENTER)
        self.assertFalse(client.writes)
        self.assertEqual(view.form.text, "Draft kept on resize")

    def test_public_seams_action_provider_detail_provider_and_subpage(self) -> None:
        class _DummySubpage:
            name = "dummy"

            def handle_key(self, event, rows: int) -> bool:
                return not (isinstance(event, Key) and event.name == ESCAPE)

            def render_lines(self, cols: int, room: int, theme) -> list:
                return [(Span("  Dummy Subpage", theme.heading),)]

            def hints(self) -> tuple[str, ...]:
                return ("Esc back",)

        client = FixtureBoard()
        wake = Event()
        custom_opt = ActionOption(action=COMMENT, enabled=False, disabled_reason="locked by test")
        view = KanbanView(
            client,
            wake.set,
            [READY],
            action_provider=lambda _t, _b: (custom_opt,),
            detail_provider=lambda t, _c, th: [(Span(f"  CUSTOM DETAIL {t.ref.id}", th.heading),)],
        )
        view.handle_key(Key(CHAR, "a"), 10)
        settled(view, wake)
        theme = make_app()[0].theme
        lines = view.board_lines(80, 10, theme)
        self.assertIn(f"    {CHOICE_MARK}{COMMENT.label} (locked by test)",
                      ["".join(s.text for s in line) for line in lines])
        view.handle_key(Key(ENTER), 10)
        self.assertIn("locked by test", view.problem)
        self.assertFalse(client.writes)

        view.handle_key(Key(ESCAPE), 10)
        view.handle_key(Key(ENTER), 10)
        settled(view, wake)
        lines = view.board_lines(80, 10, make_app()[0].theme)
        self.assertTrue(any("CUSTOM DETAIL" in "".join(s.text for s in ln) for ln in lines))

        view.open_subpage(_DummySubpage())
        self.assertEqual(view.page, "subpage")
        sub_lines = view.board_lines(80, 10, make_app()[0].theme)
        self.assertTrue(any("Dummy Subpage" in "".join(s.text for s in ln) for ln in sub_lines))
        view.handle_key(Key(ESCAPE), 10)
        self.assertEqual(view.page, "list")

    def test_warmed_navigation_latency_sample(self) -> None:
        client = self._client()
        app, _ = make_app()
        view, _ = _open_client_board(app, client, size=(80, 24))
        drawn(app)
        samples_ms: list[float] = []
        for _ in range(25):
            t0 = time.perf_counter()
            key(app, DOWN)
            drawn(app)
            samples_ms.append((time.perf_counter() - t0) * 1000.0)
        samples_ms.sort()
        p95 = samples_ms[int(len(samples_ms) * 0.95)]
        self.assertLess(p95, 100.0, f"Warmed nav p95={p95:.2f}ms")

    def test_app_inspector_reads_evidence_off_thread_once_per_open(self) -> None:
        app, _ = make_app()
        app.environ = {"HERMES_KANBAN_HOME": str(self.fixture_home), "PATH": ""}
        wake = Event()
        app._wake_loop = wake.set
        app._kanban("")
        view = app.kanban_focus
        assert view is not None
        settled(view, wake)
        renderer_thread = current_thread()
        read_threads = []
        read_evidence = TicketEvidenceReader.read_evidence

        def read(reader, *args, **kwargs):
            read_threads.append(current_thread())
            return read_evidence(reader, *args, **kwargs)

        with patch.object(TicketEvidenceReader, "read_evidence", read):
            for _ in range(2):
                key(app, ENTER)
                settled(view, wake)
                self.assertEqual(view._subpage.name, "ticket_drilldown")
                for cols in (80, 60, 100):
                    app.terminal.screen.resize(24, cols)  # type: ignore[attr-defined]
                    app.size = (cols, 24)
                    self.assertRegex("\n".join(drawn(app)), r"\[(?:1/7 Overview|1:overview)\]")
                key(app, ESCAPE)
        self.assertEqual(len(read_threads), 2)
        self.assertTrue(all(thread is not renderer_thread for thread in read_threads))

    def test_app_integrated_def_wiring_walkthrough_sizes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="omh-kanban-walk-") as tmp:
            home = Path(tmp) / "hermes_home"
            build_kanban_full_fixture(home, total_default_tasks=250, archived_count=10, hermes_repo=None)
            env = {
                "PATH": "",
                "HOME": tmp,
                "OMH_HOME": str(Path(tmp) / "omh_home"),
                "HERMES_KANBAN_HOME": str(home),
                "HERMES_HOME": str(home),
            }
            for cols, rows in ((40, 12), (80, 24), (120, 36)):
                with self.subTest(size=(cols, rows)):
                    app, _ = make_app(cols=cols, rows=rows)
                    try:
                        app.environ = env
                        wake = Event()
                        app._wake_loop = wake.set
                        app._kanban("")
                        view = app.kanban_focus
                        self.assertIsNotNone(view)
                        assert view is not None
                        self.assertIsNotNone(view.on_create)
                        self.assertIsNotNone(view.on_operations)
                        self.assertIsNotNone(view.on_action)
                        self.assertIsNotNone(view.action_executor)
                        self.assertIsNotNone(view.detail_loader)
                        settled(view, wake)
                        self.assertTrue(view.tickets)
                        self.assertFalse(app.terminal.screen.alternate)

                        key(app, CHAR, "c")
                        self.assertEqual(view.page, "subpage")
                        self.assertEqual(view._subpage.name, "triage_capture")
                        key(app, ESCAPE)
                        self.assertEqual(view.page, "list")

                        key(app, CHAR, "o")
                        self.assertEqual(view.page, "subpage")
                        self.assertEqual(view._subpage.name, "operations")
                        key(app, ESCAPE)
                        self.assertEqual(view.page, "list")

                        key(app, ENTER)
                        settled(view, wake)
                        self.assertEqual(view.page, "subpage")
                        self.assertEqual(view._subpage.name, "ticket_drilldown")
                        rendered = "\n".join(drawn(app))
                        self.assertRegex(rendered, r"\[(?:1/7 Overview|1:overview)\]")
                        assert_contains(self, rendered, view.target().ref.id, "Blocker:", "Body:")
                        key(app, ESCAPE)
                        self.assertEqual(view.page, "list")

                        wake.clear()
                        key(app, CHAR, "a")
                        settled(view, wake)
                        assert_attributes(self, view, page="actions", problem="")
                        keys = {opt.action.key for opt in view._action_options()}
                        self.assertTrue({"drilldown", "edit", "link", "attach"}.issubset(keys))
                        self.assertTrue({"comment", "unblock", "archive"}.issubset(keys))
                        drill_idx = next(i for i, opt in enumerate(view._action_options()) if opt.action.key == "drilldown")
                        while view.action_index < drill_idx:
                            key(app, DOWN)
                        wake.clear()
                        key(app, ENTER)
                        settled(view, wake)
                        self.assertEqual(view.page, "subpage")
                        self.assertEqual(view._subpage.name, "ticket_drilldown")
                        key(app, ESCAPE)
                        key(app, ESCAPE)
                        key(app, ESCAPE)
                        self.assertIsNone(app.kanban_focus)
                    finally:
                        app._shutdown()
            sidecars = {p.name for p in home.iterdir() if p.name.startswith("kanban.db-")}
            self.assertEqual(sidecars, set())

    def test_refresh_keeps_off_page_form_target_and_draft(self) -> None:
        app, _ = make_app()
        client = FixtureBoard()
        view, wake = open_board(app, client, visible=True)
        original = view.current()
        assert original is not None
        key(app, CHAR, "a")
        settled(view, wake)
        key(app, ENTER)
        type_text(app, "Draft for the original ticket")
        before = view.snapshot_draft()
        client.tickets = [t for t in client.tickets if t.ref != original.ref]
        view.request_refresh()
        settled(view, wake)
        self.assertEqual(view.snapshot_draft(), before)
        self.assertEqual(view.target().ref if view.target() else None, original.ref)
        self.assertFalse(client.writes)

    def test_cancelled_action_load_cannot_change_a_confirmed_actions_pin(self) -> None:
        ticket = Ticket(TicketRef("demo", "t_aaaa1111"), "Target", "ready")
        old_pin = PreconditionPin(expected_revision="old")
        shown_pin = PreconditionPin(expected_revision="shown")
        started, release, abandoned_finished, wake = Event(), Event(), Event(), Event()
        calls: list[PreconditionPin] = []
        submitted: list[PreconditionPin | None] = []
        archive = Action("archive", "Archive ticket", "Archive", "Reason")

        def provider(_ticket, _board):
            pin = shown_pin if calls else old_pin
            calls.append(pin)
            if pin is old_pin:
                started.set()
                release.wait(5)
                abandoned_finished.set()
            return (ActionOption(archive, confirm=True, pin=pin),)

        def execute(target, action, text, pin):
            submitted.append(pin)
            return target, "Archived"

        view = KanbanView(FixtureBoard(), wake.set, [ticket], action_provider=provider, action_executor=execute)
        # FixtureBoard.show resolves only tickets in its own list.
        view.client.tickets = [ticket]
        try:
            view.handle_key(Key(CHAR, "a"), 12)
            self.assertTrue(started.wait(5))
            view.handle_key(Key(ESCAPE), 12)
            view.handle_key(Key(CHAR, "a"), 12)
            settled(view, wake)
            view.handle_key(Key(ENTER), 12)
            view.handle_key(Key(ENTER), 12)
            self.assertTrue(view.confirming_action)
            release.set()
            self.assertTrue(abandoned_finished.wait(5))
            self.assertTrue(wake.wait(5))
            wake.clear()
            self.assertFalse(view.take())
            view.handle_key(Key(CHAR, "y"), 12)
            settled(view, wake)
            self.assertEqual(submitted, [shown_pin])
        finally:
            release.set()

    def test_action_options_cached_and_confirm_gate_enforced_with_cancel_default(self) -> None:
        from omh.tui.keys import UP

        ref = TicketRef("demo", "t_aaaa1111")
        ticket = Ticket(ref, "Review target", "ready", "worker1", profiles=("worker1", "worker2"))
        provider_calls = 0
        executed: list[tuple[str, str]] = []

        class _StubClient:
            def board(self) -> str:
                return "demo"

            def list(self, board: str) -> list[Ticket]:
                return [ticket]

            def show(self, target_ref: TicketRef) -> Ticket:
                return ticket

        def action_provider(t: Ticket, _board_info: object) -> tuple[ActionOption, ...]:
            nonlocal provider_calls
            provider_calls += 1
            return (
                ActionOption(action=Action("archive", "Archive ticket", "Archive", "Reason"), enabled=True, confirm=True),
                ActionOption(action=Action("reassign", "Reassign & reclaim", "Reassign", "Profile"), enabled=True, confirm=True),
            )

        def executor(t: Ticket, action: Action, text: str, pin: object) -> tuple[Ticket | None, str]:
            executed.append((action.key, text))
            return (t, f"Applied {action.key}")

        wake = Event()
        view = KanbanView(
            _StubClient(),  # type: ignore[arg-type]
            wake.set,
            [ticket],
            action_provider=action_provider,
            action_executor=executor,
        )
        view.handle_key(Key(CHAR, "a"), 12)
        settled(view, wake)
        self.assertEqual(provider_calls, 1)

        # Stepping through actions and rendering multiple times must hit the cache (no extra provider calls).
        app, _ = make_app()
        for _ in range(5):
            view.handle_key(Key(DOWN), 12)
            view.inline_lines(80, 12, app.theme)
            view.handle_key(Key(UP), 12)
            view.inline_lines(80, 12, app.theme)
        self.assertEqual(provider_calls, 1)
        self.assertEqual(view.action_index, 0)

        # Archive sets confirm=True; first Enter arms confirmation with Cancel default (Enter cancels).
        view.handle_key(Key(ENTER), 12)
        self.assertEqual(view.page, "form")
        view.handle_key(Key(ENTER), 12)
        self.assertTrue(view.confirming_action)
        self.assertEqual(executed, [])
        # Pressing Enter on confirmation cancels (Cancel default).
        view.handle_key(Key(ENTER), 12)
        self.assertFalse(view.confirming_action)
        self.assertEqual(executed, [])
        # Explicit 'y' submits.
        view.handle_key(Key(ENTER), 12)
        self.assertTrue(view.confirming_action)
        wake.clear()
        view.handle_key(Key(CHAR, "y"), 12)
        settled(view, wake)
        self.assertEqual(executed, [("archive", "")])

        # Reassign opens profile picker and requires confirmation before execution.
        wake.clear()
        view.handle_key(Key(CHAR, "a"), 12)
        settled(view, wake)
        view.handle_key(Key(DOWN), 12)
        view.handle_key(Key(ENTER), 12)
        self.assertEqual(view.page, "profiles")
        view.handle_key(Key(ENTER), 12)
        self.assertTrue(view.confirming_action)
        self.assertEqual(len(executed), 1)
        wake.clear()
        view.handle_key(Key(CHAR, "y"), 12)
        settled(view, wake)
        self.assertEqual(executed[-1], ("reassign", "worker2"))


class KanbanStripHostIntegrationTests(unittest.TestCase):
    """T1, T3, T4, T5, T6, mouse clicks, ticket staging, and all-boards host integration."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.TemporaryDirectory(prefix="omh-kstrip-host-")
        cls.fixture_home = Path(cls._tmpdir.name) / "hermes_home"
        build_kanban_full_fixture(cls.fixture_home, total_default_tasks=250, archived_count=10, hermes_repo=None)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmpdir.cleanup()

    def _env(self, home: Path | None = None) -> dict[str, str]:
        root = home or self.fixture_home
        return {
            "PATH": "",
            "HOME": str(root.parent),
            "HERMES_HOME": str(root),
            "HERMES_KANBAN_HOME": str(root),
            "OMH_HOME": str(root.parent / "omh_home"),
        }

    def test_t1_board_scoped_needs_you_chip_and_agent_count_separation(self) -> None:
        from omh.tui.kanban_actions import KanbanClient

        app, _ = make_app(cols=120, rows=24)
        app.hud = HudSnapshot(app.stored_id, {
            "privacy": "metadata_only",
            "active": True,
            "subagents": {"rows": [
                {"subagent_id": "sa-1", "name": "worker", "state": "running", "action": "Investigating"},
                {"lane_backend": "kanban", "board": "default", "task_id": "1234abcd",
                 "full_task_id": "t_1234abcd", "action": "Blocked ticket", "native_status": "blocked",
                 "state": "blocked"},
                {"lane_backend": "kanban", "board": "default", "task_id": "2345abcd",
                 "full_task_id": "t_2345abcd", "action": "Ready ticket", "native_status": "ready",
                 "state": "queued"},
            ]},
        }, app.wall_clock())
        app.kanban_needs_known = True
        app.kanban_needs_board_present = True
        app.kanban_needs_you = 3
        screen = "\n".join(drawn(app))
        self.assertIn("1 agent", screen)
        self.assertNotIn("3 agents", screen)
        self.assertIn("3 Needs You", screen)

        app.kanban_needs_you = 0
        screen_zero = "\n".join(drawn(app))
        self.assertIn("0 Needs You", screen_zero)
        self.assertNotIn("Needs You ?", screen_zero)

        app.kanban_needs_you = None
        screen_unavailable = "\n".join(drawn(app))
        self.assertIn("Needs You ?", screen_unavailable)
        self.assertNotIn("0 Needs You", screen_unavailable)

        # Real background poll distinguishes populated, empty, absent, and corrupt boards.
        with tempfile.TemporaryDirectory(prefix="omh-kstrip-poll-") as tmp:
            root = Path(tmp) / "hermes_home"
            root.mkdir()
            app_poll, _ = make_app(cols=120, rows=24)
            try:
                app_poll.environ = self._env(root)
                wake = Event()
                app_poll._wake_loop = wake.set
                app_poll._poll_kanban_needs(force=True)
                self.assertTrue(wake.wait(2))
                app_poll._take_kanban_needs()
                self.assertEqual(app_poll.kanban_needs_you, 0)
                self.assertFalse(app_poll.kanban_needs_board_present)
                self.assertEqual(app_poll._kanban_needs_chip(), "")

                (root / "board.json").write_text("{}", encoding="utf-8")
                wake.clear()
                app_poll._poll_kanban_needs(force=True)
                self.assertTrue(wake.wait(2))
                app_poll._take_kanban_needs()
                self.assertEqual(app_poll.kanban_needs_you, 0)
                self.assertTrue(app_poll.kanban_needs_board_present)
                self.assertEqual(app_poll._kanban_needs_chip(), "0 Needs You")

                (root / "kanban.db").write_text("not a sqlite db", encoding="utf-8")
                wake.clear()
                app_poll._poll_kanban_needs(force=True)
                self.assertTrue(wake.wait(2))
                app_poll._take_kanban_needs()
                self.assertIsNone(app_poll.kanban_needs_you)
                self.assertEqual(app_poll._kanban_needs_chip(), "Needs You ?")

                client = KanbanClient(self._env())
                expected = client.needs_you_count("default")
                self.assertIsInstance(expected, int)
                app_poll.environ = self._env()
                wake.clear()
                app_poll._poll_kanban_needs(force=True)
                self.assertTrue(wake.wait(2))
                app_poll._take_kanban_needs()
                self.assertEqual(app_poll.kanban_needs_you, expected)
            finally:
                app_poll._shutdown()

    def test_t3_down_enters_kanban_keeping_draft_and_caret_std_and_vim(self) -> None:
        for vim_mode in (False, True):
            with self.subTest(vim=vim_mode):
                app, _ = make_app(cols=100, rows=24)
                if vim_mode:
                    app.composer.vim = True
                    app.composer.normal = True
                set_hud(app, BLOCKED, READY)
                if vim_mode:
                    key(app, CHAR, "i")
                type_text(app, "line one")
                key(app, ENTER, shift=True)
                type_text(app, "line two")
                drawn(app)
                # Move to line 1: Down must move inside the composer, not enter Kanban.
                key(app, UP)
                if vim_mode:
                    key(app, ESCAPE)  # Vim NORMAL mode on line 1
                screen_line1 = "\n".join(drawn(app))
                self.assertNotIn("↓ Kanban", screen_line1)
                key(app, DOWN)
                self.assertIsNone(app.kanban_focus)
                # Now on last line: hint appears and Down enters Kanban preserving draft & caret.
                key(app, LEFT)
                expected_text = app.composer.text
                expected_caret = app.composer.caret
                expected_normal = app.composer.normal
                screen_last = "\n".join(drawn(app))
                self.assertIn("↓ Kanban", screen_last)
                # Ctrl+N must not hijack a non-empty composer.
                key(app, CHAR, "n", ctrl=True)
                self.assertIsNone(app.kanban_focus)
                # Plain Down enters Kanban without disturbing draft or caret.
                key(app, DOWN)
                self.assertIsNotNone(app.kanban_focus)
                self.assertEqual(app.composer.text, expected_text)
                self.assertEqual(app.composer.caret, expected_caret)
                key(app, ESCAPE)
                self.assertIsNone(app.kanban_focus)
                self.assertEqual(app.composer.text, expected_text)
                self.assertEqual(app.composer.caret, expected_caret)
                self.assertEqual(app.composer.normal, expected_normal)

        # History browsing keeps Down for stepping history.
        app_hist, _ = make_app(cols=100, rows=24)
        app_hist.composer.history = ["older prompt"]
        set_hud(app_hist, BLOCKED)
        type_text(app_hist, "current draft")
        drawn(app_hist)
        key(app_hist, UP)
        self.assertEqual(app_hist.composer.text, "older prompt")
        key(app_hist, DOWN)
        self.assertIsNone(app_hist.kanban_focus)
        self.assertEqual(app_hist.composer.text, "current draft")

        # Pending Vim grammar (count/operator) and Visual mode never steal Down for Kanban.
        app_vim, _ = make_app(cols=100, rows=24)
        app_vim.composer.vim = True
        app_vim.composer.normal = True
        set_hud(app_vim, BLOCKED)
        key(app_vim, CHAR, "i")
        type_text(app_vim, "draft")
        key(app_vim, ESCAPE)
        drawn(app_vim)
        key(app_vim, CHAR, "d")
        self.assertTrue(app_vim.composer.pending)
        key(app_vim, DOWN)
        self.assertIsNone(app_vim.kanban_focus)
        key(app_vim, ESCAPE)
        key(app_vim, CHAR, "v")
        self.assertTrue(app_vim.composer.visual)
        key(app_vim, DOWN)
        self.assertIsNone(app_vim.kanban_focus)

    def test_t4_kanban_routes_preserve_suspended_draft_and_help(self) -> None:
        app, _ = make_app(cols=120, rows=24)
        app.environ = self._env()
        wake = Event()
        app._wake_loop = wake.set
        client = KanbanClient(app.environ)
        default_tickets = client.list("default")
        self.assertTrue(default_tickets)
        first_id = default_tickets[0].ref.id

        # Create a suspended Kanban view with an active draft.
        saved_view, saved_wake = open_board(app, FixtureBoard(), visible=True)
        key(app, CHAR, "a")
        settled(saved_view, saved_wake)
        key(app, ENTER)
        self.assertEqual(saved_view.page, "form")
        type_text(app, "keep this reply draft")
        self.assertTrue(saved_view.has_active_draft)
        app._suspend_kanban(saved_view)
        app.kanban_focus = None
        self.assertIs(app.kanban_suspended, saved_view)

        def settle_current(view: KanbanView) -> None:
            for _ in range(10):
                if view.take():
                    return
                self.assertTrue(wake.wait(2), "background read did not complete")
                wake.clear()
            self.fail("background read did not produce a view update")

        # /kanban needs must NOT discard the suspended draft.
        app._kanban("needs")
        self.assertIs(app.kanban_suspended, saved_view)
        self.assertIsNotNone(app.kanban_focus)
        settle_current(app.kanban_focus)

        # /kanban board BOARD pins the board and keeps the suspended draft.
        other_board = next((b.slug for b in client.boards() if b.slug != "default"), "default")
        app._kanban(f"board {other_board}")
        self.assertIs(app.kanban_suspended, saved_view)
        assert app.kanban_focus is not None
        settle_current(app.kanban_focus)
        self.assertEqual(app.kanban_focus.board, other_board)

        # /kanban ticket [BOARD/]ID opens the inspector directly and keeps the suspended draft.
        app._kanban(f"ticket default/{first_id}")
        self.assertIs(app.kanban_suspended, saved_view)
        assert app.kanban_focus is not None
        settle_current(app.kanban_focus)
        self.assertEqual(app.kanban_focus.page, "subpage")
        self.assertEqual(getattr(app.kanban_focus._subpage, "name", None), "ticket_drilldown")

        # Unknown ticket ID renders an honest inline error without crashing.
        app._kanban("ticket default/t_9999dead")
        self.assertIs(app.kanban_suspended, saved_view)
        assert app.kanban_focus is not None
        settle_current(app.kanban_focus)
        self.assertTrue(app.kanban_focus.problem)

        # /kanban new [BOARD] opens the inline create form and keeps the suspended draft.
        app._kanban("new default")
        self.assertIs(app.kanban_suspended, saved_view)
        assert app.kanban_focus is not None
        self.assertEqual(app.kanban_focus.page, "subpage")
        self.assertTrue(app.kanban_focus.has_active_draft)

        # /kanban all and /kanban needs all open all-boards Needs You.
        app._kanban("all")
        self.assertIs(app.kanban_suspended, saved_view)
        assert app.kanban_focus is not None
        settle_current(app.kanban_focus)
        self.assertEqual(app.kanban_focus.page, "all_boards")
        self.assertIsNotNone(app.kanban_focus.all_boards)
        app._kanban("needs all")
        self.assertIs(app.kanban_suspended, saved_view)
        assert app.kanban_focus is not None
        settle_current(app.kanban_focus)
        self.assertEqual(app.kanban_focus.page, "all_boards")

        # /kanban resume brings back the saved draft intact.
        app._kanban("resume")
        self.assertIs(app.kanban_focus, saved_view)
        assert saved_view.form is not None
        self.assertEqual(saved_view.form.text, "keep this reply draft")

        # /kanban help shows command help in the transcript without losing the workspace.
        app._kanban("help")
        help_text = "\n".join(
            part_text
            for block in app.transcript.blocks
            for part_text in (
                [t for t, _ in getattr(block, "parts", ())]
                + [getattr(block, "text", "")]
            )
            if part_text
        )
        for expected in ("/kanban ticket", "/kanban board", "/kanban new", "/kanban all", "/kanban resume"):
            self.assertIn(expected, help_text)

    def test_t5_w_expands_activity_strip_on_same_ticket(self) -> None:
        from omh.tui.kanban_actions import KanbanClient

        app, _ = make_app(cols=120, rows=24)
        app.environ = self._env()
        wake = Event()
        app._wake_loop = wake.set
        client = KanbanClient(app.environ)
        tickets = client.list("default")[:2]
        self.assertEqual(len(tickets), 2)
        set_hud(app, tickets[0], tickets[1])
        drawn(app)
        key(app, DOWN)
        assert app.kanban_focus is not None
        self.assertTrue(app.kanban_focus.activity)
        key(app, DOWN)  # move to second ticket
        self.assertEqual(app.kanban_focus.target().ref, tickets[1].ref)
        key(app, CHAR, "w")
        expanded = app.kanban_focus
        assert expanded is not None
        self.assertFalse(expanded.activity)
        settled(expanded, wake)
        self.assertEqual(expanded.board, tickets[1].ref.board)
        self.assertEqual(expanded.current().ref, tickets[1].ref)

    def test_t6_hidden_and_saved_chips_when_roster_or_paused_dag_takes_strip(self) -> None:
        app, _ = make_app(cols=120, rows=24)
        set_hud(app, BLOCKED, READY)
        drawn(app)
        # Enter activity strip without draft, then start a subagent: roster hides Kanban and chip discloses it.
        key(app, DOWN)
        self.assertIsNotNone(app.kanban_focus)
        app.roster.apply(SUBAGENT_START, {"subagent_id": "sa-1", "goal": "Reading files"}, app.clock())
        screen_hidden = "\n".join(drawn(app))
        self.assertIsNone(app.kanban_focus)
        self.assertIn("Kanban hidden", screen_hidden)
        self.assertIn("/kanban", screen_hidden)

        # Now suspend a draft-bearing Kanban view while a subagent is running: chip discloses saved draft + resume.
        app.roster.agents.clear()
        view, wake = open_board(app, FixtureBoard(), visible=True)
        key(app, CHAR, "a")
        settled(view, wake)
        key(app, ENTER)
        type_text(app, "saved form text")
        self.assertTrue(view.has_active_draft)
        app.roster.apply(SUBAGENT_START, {"subagent_id": "sa-2", "goal": "Editing"}, app.clock())
        app._suspend_kanban(view)
        app.kanban_focus = None
        screen_saved = "\n".join(drawn(app))
        self.assertIn("Kanban draft saved", screen_saved)
        self.assertIn("/kanban resume", screen_saved)

        # Paused DAG with suspended draft also discloses /kanban resume.
        app.roster.agents.clear()
        app.hud = HudSnapshot(app.stored_id, {
            "privacy": "metadata_only",
            "active": True,
            "delegation_graph": {
                "run_id": "dag-1",
                "dag_paused": True,
                "nodes": [
                    {"id": "root", "kind": "root", "state": "running"},
                    {"id": "n1", "kind": "task", "state": "running", "label": "step"},
                ],
                "edges": [],
            },
        }, app.wall_clock())
        screen_dag = "\n".join(drawn(app))
        self.assertIn("/kanban resume", screen_dag)

    def test_ticket_staging_appends_ref_without_sending_and_respects_masked(self) -> None:
        app, gw = make_app(cols=120, rows=24)
        type_text(app, "Please look at")
        view = app._build_kanban_view(FixtureBoard(), [BLOCKED, READY], board="demo")
        app.kanban_focus = view
        drawn(app)
        key(app, CHAR, "i")
        self.assertEqual(app.composer.text, f"Please look at {BLOCKED.ref.board}/{BLOCKED.ref.id}")
        self.assertEqual(gw.calls, [])
        self.assertIn("not sent", view.message)
        # Masked prompt refuses staging.
        app.composer.masked = True
        before = app.composer.text
        key(app, CHAR, "i")
        self.assertEqual(app.composer.text, before)
        self.assertIn("masked", view.message)

    def test_mouse_clicks_on_expanded_and_hud_kanban_rows_leave_wheel_unchanged(self) -> None:
        app, _ = make_app(cols=100, rows=24)
        app.environ = self._env()
        wake = Event()
        app._wake_loop = wake.set
        app._on_input(Key(CHAR, "l", ctrl=True))
        app._kanban("")
        view = app.kanban_focus
        assert view is not None
        settled(view, wake)
        drawn(app)
        self.assertTrue(app.kanban_clickable)
        last = app.region.last_row(app.size[1])
        assert last is not None
        above, target_ref = next(iter(app.kanban_clickable.items()))
        click_y = last - above + 1
        # Wheel up over Kanban row still lends mouse to terminal scrollback.
        app._on_mouse(Mouse(WHEEL_UP, 5, click_y, pressed=True))
        self.assertTrue(app.wheel_lent)
        app.wheel_lent = False
        # Plain left-click opens the clicked ticket's inspector.
        app._on_mouse(Mouse(BUTTON_LEFT, 5, click_y, pressed=True))
        settled(view, wake)
        self.assertEqual(view.page, "subpage")
        self.assertEqual(getattr(view._subpage, "name", None), "ticket_drilldown")
        self.assertEqual(view.selected.ref, target_ref)
        # While controls/inspector are open, clickable map is cleared so clicks never replace controls.
        drawn(app)
        self.assertEqual(app.kanban_clickable, {})

        # Unfocused HUD activity row click focuses and opens that exact ticket.
        app2, _ = make_app(cols=100, rows=24)
        app2.environ = self._env()
        wake2 = Event()
        app2._wake_loop = wake2.set
        app2._on_input(Key(CHAR, "l", ctrl=True))
        tickets = KanbanClient(app2.environ).list("default")[:2]
        set_hud(app2, tickets[0], tickets[1])
        drawn(app2)
        self.assertTrue(app2.kanban_clickable)
        last2 = app2.region.last_row(app2.size[1])
        assert last2 is not None
        target_above, hud_ref = next(iter(app2.kanban_clickable.items()))
        app2._on_mouse(Mouse(BUTTON_LEFT, 5, last2 - target_above + 1, pressed=True))
        self.assertIsNotNone(app2.kanban_focus)
        settled(app2.kanban_focus, wake2)
        self.assertEqual(app2.kanban_focus.selected.ref, hud_ref)

    def test_suspend_and_exit_stop_live_follow(self) -> None:
        app, _ = make_app(cols=100, rows=24)
        view, _wake = open_board(app, FixtureBoard(), visible=True)
        stopped = []

        class _FollowingInspector:
            name = "ticket_drilldown"

            def handle_key(self, _event, _rows):
                return False

            def render_lines(self, _cols, _room, _theme):
                return []

            def stop_follow(self):
                stopped.append("stopped")

        view.open_subpage(_FollowingInspector())
        app._suspend_kanban(view)
        self.assertEqual(stopped, ["stopped"])

    def test_kanban_readonly_skips_sidecars_when_idle_and_sees_active_wal(self) -> None:
        with tempfile.TemporaryDirectory(prefix="omh-kanban-sidecars-") as tmp:
            home = Path(tmp) / "hermes_home"
            build_kanban_full_fixture(home, total_default_tasks=250, archived_count=10, hermes_repo=None)
            db_path = home / "kanban.db"
            self.assertEqual({p.name for p in home.iterdir() if p.name.startswith("kanban.db-")}, set())
            self.assertTrue(_no_connection_open(db_path))

            env = {
                "PATH": "",
                "HOME": tmp,
                "OMH_HOME": str(Path(tmp) / "omh_home"),
                "HERMES_KANBAN_HOME": str(home),
                "HERMES_HOME": str(home),
            }
            client = KanbanClient(env)
            baseline = client.needs_you_count("default")
            self.assertIsInstance(baseline, int)
            assert baseline is not None
            page = client.query(BoardQuery(board="default", lens="all", limit=10))
            self.assertTrue(page.tickets)
            self.assertTrue(client.list("default"))
            ticket = client.show(page.tickets[0].ref)
            self.assertIsNotNone(ticket)
            client.all_boards_needs_you()
            ops_receipt = KanbanOperationsService(env).read_board_view("stats", "default")
            self.assertTrue(ops_receipt.ok)
            TicketEvidenceReader(env).read_evidence(page.tickets[0].ref)
            # Quiescent read-only queries must not materialize -wal/-shm sidecars.
            self.assertEqual({p.name for p in home.iterdir() if p.name.startswith("kanban.db-")}, set())

            # With an active WAL writer open, reads switch off immutable=1 and see uncommitted checkpoints.
            with closing(sqlite3.connect(str(db_path))) as writer:
                writer.execute("PRAGMA journal_mode=WAL")
                cols = [row[1] for row in writer.execute("PRAGMA table_info(tasks)").fetchall()]
                sample = writer.execute(
                    "SELECT * FROM tasks WHERE status='blocked' "
                    "AND COALESCE(block_kind,'') IN ('','needs_input','capability') "
                    "AND COALESCE(claim_lock,'') = '' AND worker_pid IS NULL LIMIT 1"
                ).fetchone()
                self.assertIsNotNone(sample)
                assert sample is not None
                new_row = list(sample)
                new_row[cols.index("id")] = "t_deadbeef"
                placeholders = ",".join("?" for _ in cols)
                writer.execute(f"INSERT INTO tasks ({','.join(cols)}) VALUES ({placeholders})", new_row)
                writer.commit()
                self.assertFalse(_no_connection_open(db_path))
                self.assertEqual(client.needs_you_count("default"), baseline + 1)

    def test_shutdown_joins_kanban_needs_poll_thread(self) -> None:
        app, _ = make_app(cols=80, rows=24)
        started = Event()
        release = Event()

        def slow_poll() -> None:
            started.set()
            release.wait(2.0)

        worker = Thread(target=slow_poll, name="omh-kanban-needs", daemon=True)
        app._kanban_needs_thread = worker
        worker.start()
        self.assertTrue(started.wait(1.0))
        timer = Timer(0.05, release.set)
        timer.start()
        try:
            app._shutdown()
        finally:
            release.set()
            timer.cancel()
        self.assertFalse(worker.is_alive())


if __name__ == "__main__":
    unittest.main()
