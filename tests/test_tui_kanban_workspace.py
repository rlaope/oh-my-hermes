"""Tests for /kanban inline workspace: 10k/archive query, board pinning, focus/resume, seams, and 40x12/80x24/120x36 layout."""
from __future__ import annotations

from _assertions import assert_attributes, assert_contains
import shutil
import tempfile
import time
import unicodedata
import unittest
from pathlib import Path
from threading import Event, current_thread
from unittest.mock import patch
import sqlite3
from contextlib import closing

from omh.tui.gateway import ServerRequest
from omh.tui.kanban_actions import COMMENT, KanbanClient, Action, TASK_ID, Ticket, TicketRef
from omh.tui.kanban_guards import PreconditionPin
from omh.tui.kanban_query import BoardQuery, LENSES, query_board_sqlite, query_tickets_memory
from omh.tui.kanban_ticket import TicketEvidenceReader
from omh.tui.kanban_view import ActionOption, KanbanView
from omh.tui.keys import CHAR, DOWN, ENTER, ESCAPE, LEFT, TAB, Key, Paste
from omh.tui.prompts import CHOICE_MARK
from omh.tui.style import Span

from fixtures.kanban_full.build_fixture import build_kanban_full_fixture
from test_tui_choice_ui import armed
from test_tui_kanban_actions import (
    READY,
    FixtureBoard,
    drawn,
    key,
    make_app,
    open_board,
    settled,
    type_text,
)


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

    def test_app_details_read_evidence_off_thread_once_per_open(self) -> None:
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
                for cols in (80, 60, 100):
                    app.terminal.screen.resize(24, cols)  # type: ignore[attr-defined]
                    app.size = (cols, 24)
                    self.assertIn("prio:", "\n".join(drawn(app)))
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
                    self.assertEqual(view.page, "details")
                    if cols >= 80:
                        detail_lines = drawn(app)
                        self.assertTrue(
                            any("prio:" in ln or "comments:" in ln for ln in detail_lines),
                            f"unexpected details at {(cols, rows)}: {detail_lines}",
                        )
                    else:
                        rendered = ["".join(sp.text for sp in ln) for ln in view.board_lines(cols, 12, app.theme)]
                        self.assertTrue(
                            any("prio:" in ln or "comments:" in ln for ln in rendered),
                            f"unexpected 40x12 details: {rendered}",
                        )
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


if __name__ == "__main__":
    unittest.main()
