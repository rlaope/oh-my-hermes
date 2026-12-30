"""Regression tests for Lane A `/dag` persisted run history, async reader, and Runs picker."""

from __future__ import annotations

import threading
import time
import unittest
from unittest.mock import patch

import _load_local_omh  # noqa: F401

from _assertions import assert_contains
from _delegation_graphs import dag_export_run, owner_mock  # noqa: E402
from omh.tui.dag_history import (  # noqa: E402
    DagHistoryContext,
    DagHistoryReader,
    DagRunPin,
)
from omh.tui.dag_pager import DagPager  # noqa: E402
from omh.tui.keys import (  # noqa: E402
    CHAR, DOWN, END, ENTER, ESCAPE, HOME, PAGE_DOWN, PAGE_UP, UP, WHEEL_DOWN, WHEEL_UP, Key, Mouse,
)
from omh.tui.style import TRUECOLOR  # noqa: E402
from test_tui_delegation_block import press, screen, with_hud  # noqa: E402
from test_tui_modes import make_app  # noqa: E402
from test_tui_muscle_memory import send  # noqa: E402


def _saved_graph(
    run_id: str = "r-saved",
    owner_session_id: str = "sess-1",
    *,
    status: str = "settled",
    state: str = "done",
    title: str = "Saved task",
    omh_home: str = "/tmp/omh",
    canonical_root: str = "/tmp/hermes",
) -> dict:
    graph = dag_export_run()
    graph["scope"] = "session"
    graph["status"] = status
    graph["dag_run"] = run_id
    graph["owner_session_id"] = owner_session_id
    graph["omh_home"] = omh_home
    graph["canonical_root"] = canonical_root
    for node in graph["nodes"][1:]:
        node["dag_node"] = node["id"].split(":")[-1]
        if status == "settled":
            node["state"] = state
            node["status"] = "accepted"
    graph["nodes"][1]["title"] = title
    return graph


def _run_list(session_id: str, runs: list[dict]) -> dict:
    return {
        "status": "ok",
        "error": "",
        "omh_home": "/tmp/omh",
        "canonical_root": "/tmp/hermes",
        "session_id": session_id,
        "runs": runs,
        "runs_truncated": False,
    }


def _run_entry(
    run_id: str,
    owner_session_id: str = "sess-1",
    *,
    name: str = "Export",
    state: str = "settled",
    active: bool = False,
    nodes: int = 5,
    updated_at: float = 100.0,
    ledger_pruned: bool = False,
    omh_home: str = "/tmp/omh",
    canonical_root: str = "/tmp/hermes",
) -> dict:
    return {
        "omh_home": omh_home,
        "canonical_root": canonical_root,
        "owner_session_id": owner_session_id,
        "run": run_id,
        "name": name,
        "state": state,
        "active": active,
        "nodes": nodes,
        "updated_at": updated_at,
        "ledger_pruned": ledger_pruned,
    }


def _wait_until(predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return False


class DagHistoryReaderTests(unittest.TestCase):
    def test_coalesced_requests_and_stale_generation_drop(self) -> None:
        started_first = threading.Event()
        release_first = threading.Event()
        calls: list[tuple[str, str]] = []

        def fake_list(_omh, _hermes, session_id):
            return _run_list(session_id, [_run_entry("r1"), _run_entry("r2"), _run_entry("r3")])

        def fake_build(_omh, _hermes, _session_id, *, owner_session_id, run_id, **_kw):
            calls.append((owner_session_id, run_id))
            if run_id == "r1":
                started_first.set()
                release_first.wait(timeout=2.0)
            return _saved_graph(run_id, owner_session_id)

        ctx = DagHistoryContext("/tmp/omh", "/tmp/hermes", "sess-1")
        pin1 = DagRunPin("/tmp/omh", "/tmp/hermes", "sess-1", "r1")
        pin2 = DagRunPin("/tmp/omh", "/tmp/hermes", "sess-1", "r2")
        pin3 = DagRunPin("/tmp/omh", "/tmp/hermes", "sess-1", "r3")

        reader = DagHistoryReader(list_runs=fake_list, build_graph=fake_build)
        try:
            reader.start(ctx, pin=pin1)
            self.assertTrue(started_first.wait(timeout=2.0))
            # Burst switch while r1 is blocked: r2 and r3 coalesce to r3 only.
            reader.select(ctx, pin=pin2)
            gen3 = reader.select(ctx, pin=pin3)
            release_first.set()
            self.assertTrue(_wait_until(lambda: any(r == "r3" for _s, r in calls)))
            taken: list = []

            def _poll_snap() -> bool:
                s = reader.take(expected_context=ctx, min_generation=gen3)
                if s is not None:
                    taken.append(s)
                    return True
                return False

            self.assertTrue(_wait_until(_poll_snap))
        finally:
            reader.close()

        snap = taken[0]
        self.assertEqual(snap.resolved_pin, pin3)
        self.assertNotIn(("sess-1", "r2"), calls, "intermediate coalesced request r2 was skipped")

    def test_stale_results_dropped_on_stop_or_context_change(self) -> None:
        started = threading.Event()
        release = threading.Event()

        def fake_list(_omh, _hermes, session_id):
            started.set()
            release.wait(timeout=2.0)
            return _run_list(session_id, [_run_entry("r1")])

        def fake_build(_omh, _hermes, _session_id, *, owner_session_id, run_id, **_kw):
            return _saved_graph(run_id, owner_session_id)

        ctx1 = DagHistoryContext("/tmp/omh", "/tmp/hermes", "sess-1")
        ctx2 = DagHistoryContext("/tmp/omh", "/tmp/hermes", "sess-2")
        reader = DagHistoryReader(list_runs=fake_list, build_graph=fake_build)
        try:
            reader.start(ctx1)
            self.assertTrue(started.wait(timeout=2.0))
            reader.stop()
            release.set()
            time.sleep(0.05)
            self.assertIsNone(reader.take(expected_context=ctx1))
            # Also verify context mismatch drops any snapshot.
            woke = threading.Event()
            reader.start(ctx1, wake=woke.set)
            self.assertTrue(woke.wait(timeout=2.0))
            self.assertIsNone(reader.take(expected_context=ctx2))
        finally:
            reader.close()


class DagHistoryAppTests(unittest.TestCase):
    def _make_history_app(self, *, list_runs, build_graph, rows: int = 24, cols: int = 100, clock=None):
        def factory(*, clock=time.time):
            return DagHistoryReader(clock=clock, list_runs=list_runs, build_graph=build_graph)

        opts = {
            "rows": rows,
            "cols": cols,
            "environ": {"OMH_HOME": "/tmp/omh", "HERMES_HOME": "/tmp/hermes"},
        }
        if clock is not None:
            opts["wall_clock"] = clock
        app, client = make_app(**opts)
        app.make_dag_history_reader = factory
        app.stored_id = "sess-1"
        return app, client

    def test_blocked_read_does_not_block_input_or_escape(self) -> None:
        gate = threading.Event()

        def slow_list(_omh, _hermes, session_id):
            gate.wait(timeout=2.0)
            return _run_list(session_id, [_run_entry("r1")])

        def slow_build(_omh, _hermes, _session_id, *, owner_session_id, run_id, **_kw):
            return _saved_graph(run_id, owner_session_id)

        app, _client = self._make_history_app(list_runs=slow_list, build_graph=slow_build)
        try:
            with_hud(app, None)
            t0 = time.monotonic()
            send(app, "/dag")
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 0.5, "/dag must not block on storage read")
            self.assertIsInstance(app.pager, DagPager)
            rows = "\n".join(screen(app))
            self.assertIn("Reading", rows)
            # User can immediately close with Esc while read is still blocked.
            app._on_input(Key(ESCAPE))
            self.assertIsNone(app.pager)
        finally:
            gate.set()
            if app.dag_history_reader is not None:
                app.dag_history_reader.close()

    def test_standalone_saved_view_with_no_live_hud(self) -> None:
        def fake_list(_omh, _hermes, session_id):
            return _run_list(session_id, [
                _run_entry("r-active", "sess-1", name="Active run", state="running", active=True, updated_at=50.0),
                _run_entry("r-old", "sess-0", name="Older settled", state="settled", active=False, updated_at=100.0),
            ])

        def fake_build(_omh, _hermes, _session_id, *, owner_session_id, run_id, **_kw):
            return _saved_graph(run_id, owner_session_id, status="settled", title=f"Task {run_id}")

        app, _client = self._make_history_app(list_runs=fake_list, build_graph=fake_build, rows=40, cols=100)
        try:
            with_hud(app, None)
            send(app, "/dag")
            self.assertIsInstance(app.pager, DagPager)
            self.assertTrue(_wait_until(lambda: (app._take_dag_history(), app.pager._saved_graph is not None)[1]))
            rows = "\n".join(screen(app))
            assert_contains(self, rows, "Saved run", "Task r-active", "h Runs")
        finally:
            if app.dag_history_reader is not None:
                app.dag_history_reader.close()

    def test_runs_picker_narrow_hint_navigation_and_escapability(self) -> None:
        def fake_list(_omh, _hermes, session_id):
            return _run_list(session_id, [
                _run_entry("r1", "sess-1", name="First run", state="settled", updated_at=200.0),
                _run_entry("r2", "sess-0", name="Second run", state="settled", updated_at=100.0),
            ])

        def fake_build(_omh, _hermes, _session_id, *, owner_session_id, run_id, **_kw):
            return _saved_graph(run_id, owner_session_id, status="settled", title=f"Title {run_id}")

        app, _client = self._make_history_app(list_runs=fake_list, build_graph=fake_build, rows=20, cols=48)
        try:
            with_hud(app, None)
            send(app, "/dag")
            self.assertTrue(_wait_until(lambda: (app._take_dag_history(), app.pager._saved_graph is not None)[1]))
            narrow_footer = screen(app)[-2]
            self.assertIn("h Runs", narrow_footer)
            # Open picker
            picker_rows = "\n".join(press(app, Key(CHAR, "h")))
            assert_contains(self, picker_rows, "First run", "Second run")
            # Esc backs out of picker without closing /dag
            back_rows = "\n".join(press(app, Key(ESCAPE)))
            self.assertIsInstance(app.pager, DagPager)
            self.assertIn("Title r1", back_rows)
            # Open picker again, move down, select r2
            press(app, Key(CHAR, "h"), Key(DOWN), Key(ENTER))
            self.assertTrue(_wait_until(lambda: (app._take_dag_history(), app.pager._saved_pin is not None and app.pager._saved_pin.run_id == "r2")[1]))
            rows = "\n".join(screen(app))
            self.assertIn("Title r2", rows)
            # q closes /dag
            app._on_input(Key(CHAR, "q"))
            self.assertIsNone(app.pager)
        finally:
            if app.dag_history_reader is not None:
                app.dag_history_reader.close()

    def test_pin_identity_preserved_across_hud_updates_and_live_fallback(self) -> None:
        def fake_list(_omh, _hermes, session_id):
            return {
                "status": "ok",
                "error": "",
                "omh_home": "/tmp/omh",
                "canonical_root": "/tmp/hermes",
                "session_id": session_id,
                "runs": [_run_entry("r-old", "sess-0", name="Pinned old", state="settled", updated_at=100.0)],
                "runs_truncated": False,
            }

        def fake_build(_omh, _hermes, _session_id, *, owner_session_id, run_id, **_kw):
            return _saved_graph(run_id, owner_session_id, status="settled", title="Old pinned node")

        app, _client = self._make_history_app(list_runs=fake_list, build_graph=fake_build, rows=40, cols=100)
        try:
            # Start with a live ad-hoc graph in HUD
            live_adhoc = owner_mock()
            with_hud(app, live_adhoc)
            send(app, "/dag")
            self.assertTrue(_wait_until(lambda: (app._take_dag_history(), bool(app.pager._runs))[1]))
            self.assertIn("hud-graph", "\n".join(screen(app)))
            # Open picker -> Live (current) + Pinned old; pick Pinned old
            press(app, Key(CHAR, "h"), Key(DOWN), Key(ENTER))
            self.assertTrue(_wait_until(lambda: (app._take_dag_history(), app.pager._saved_graph is not None)[1]))
            self.assertIn("Old pinned node", "\n".join(screen(app)))
            # HUD updates with a different run; pinned view must NOT be overwritten
            other_live = _saved_graph("r-other", "sess-1", status="active", title="Other live node")
            with_hud(app, other_live)
            rows = "\n".join(screen(app))
            self.assertIn("Old pinned node", rows)
            self.assertNotIn("Other live node", rows)
            # Switch back to Live (current) via picker (index 0 is Live)
            press(app, Key(CHAR, "h"), Key(UP), Key(ENTER))
            rows = "\n".join(screen(app))
            self.assertIn("Other live node", rows)
        finally:
            if app.dag_history_reader is not None:
                app.dag_history_reader.close()

    def test_header_states_last_seen_unavailable_and_empty(self) -> None:
        now = [100.0]
        mode = ["ok"]

        def fake_list(_omh, _hermes, session_id):
            if mode[0] == "empty":
                return _run_list(session_id, [])
            return _run_list(session_id, [_run_entry("r1", "sess-1", name="One", state="settled", updated_at=90.0)])

        def fake_build(_omh, _hermes, _session_id, *, owner_session_id, run_id, **_kw):
            if mode[0] == "unavailable":
                return {"status": "inactive", "unavailable": True, "unavailable_reason": "io_error",
                        "owner_session_id": owner_session_id, "dag_run": run_id}
            if mode[0] == "missing":
                return {"status": "inactive", "missing": True, "unavailable_reason": "not_found",
                        "owner_session_id": owner_session_id, "dag_run": run_id}
            return _saved_graph(run_id, owner_session_id, status="settled", title="Kept node")

        app, _client = self._make_history_app(list_runs=fake_list, build_graph=fake_build, rows=40, cols=100,
                                              clock=lambda: now[0])
        app.color_depth = TRUECOLOR
        try:
            with_hud(app, None)
            send(app, "/dag")
            self.assertTrue(_wait_until(lambda: (app._take_dag_history(), app.pager._saved_graph is not None)[1]))
            self.assertIn("Saved run", screen(app)[0])
            # Same-pin refresh fails -> Last seen (keeps drawing, no aura)
            now[0] = 115.0
            mode[0] = "unavailable"
            app.dag_history_reader.refresh()
            self.assertTrue(_wait_until(lambda: (app._take_dag_history(), app.pager._history_status == "unavailable")[1]))
            rows = "\n".join(screen(app))
            assert_contains(self, rows, "Last seen", "Kept node")
            # Pinned run missing -> Unavailable (no fallback)
            mode[0] = "missing"
            app.dag_history_reader.refresh()
            self.assertTrue(_wait_until(lambda: (app._take_dag_history(), app.pager._history_status == "missing")[1]))
            rows = "\n".join(screen(app))
            self.assertIn("Unavailable", rows)
            self.assertNotIn("Kept node", rows)
            # Empty state: no live graph and no saved run is the one-line notice, as before history; no pager stays open
            app._on_input(Key(CHAR, "q"))
            mode[0] = "empty"
            send(app, "/dag")
            self.assertTrue(_wait_until(lambda: (app._take_dag_history(), app.pager is None)[1]))
            said = [getattr(block, "text", "") for block in app.transcript.blocks]
            self.assertIn("No delegation graph: this session has no recent delegated work.", said)
        finally:
            if app.dag_history_reader is not None:
                app.dag_history_reader.close()

    def test_empty_history_with_live_graph_keeps_the_pager(self) -> None:
        def fake_list(_omh, _hermes, session_id):
            return _run_list(session_id, [])

        def fake_build(*_a, **_kw):
            raise AssertionError("an empty history builds no graph")

        app, _client = self._make_history_app(list_runs=fake_list, build_graph=fake_build, rows=40, cols=100)
        try:
            live = _saved_graph("r-live", "sess-1", status="active", title="Live node")
            with_hud(app, live)
            send(app, "/dag")
            self.assertTrue(_wait_until(lambda: (app._take_dag_history(), app.pager._history_status == "empty")[1]))
            self.assertIsInstance(app.pager, DagPager)
            self.assertIn("Live node", "\n".join(screen(app)))
        finally:
            if app.dag_history_reader is not None:
                app.dag_history_reader.close()

    def test_runs_picker_keeps_state_and_age_when_a_wide_name_is_cut(self) -> None:
        from omh.tui.width import cell_width

        def fake_list(_omh, _hermes, session_id):
            return {"status": "ok", "error": "", "omh_home": "/tmp/omh", "canonical_root": "/tmp/hermes",
                    "session_id": session_id, "runs_truncated": False,
                    "runs": [_run_entry("flex-edit", "sess-1", name="열린 문서 자유 편집 (한글) 긴 이름", state="cancelled",
                                        updated_at=100.0, ledger_pruned=True)]}

        def fake_build(_omh, _hermes, _session_id, *, owner_session_id, run_id, **_kw):
            return _saved_graph(run_id, owner_session_id, status="settled")

        app, _client = self._make_history_app(list_runs=fake_list, build_graph=fake_build, rows=20, cols=60,
                                              clock=lambda: 100.0 + 7200)
        try:
            with_hud(app, None)
            send(app, "/dag")
            self.assertTrue(_wait_until(lambda: (app._take_dag_history(), app.pager._saved_graph is not None)[1]))
            rows = press(app, Key(CHAR, "h"))
            row = next(line for line in rows if "flex-edit" in line or "열린" in line)
            assert_contains(self, row, "[cancelled] [pruned >24h]", "2h 00m ago")
            self.assertLessEqual(cell_width(row), 60)
        finally:
            if app.dag_history_reader is not None:
                app.dag_history_reader.close()

    def test_pinned_selection_loading_does_not_fall_back_to_unpinned_live_hud(self) -> None:
        allow_saved = threading.Event()
        list_done = threading.Event()

        def fake_list(_omh, _hermes, session_id):
            list_done.set()
            return _run_list(session_id, [
                _run_entry("r-live", "sess-1", name="Live run", state="running", active=True, updated_at=200.0),
                _run_entry("r-saved", "sess-0", name="Saved run", state="settled", active=False, updated_at=100.0),
            ])

        def fake_build(_omh, _hermes, _session_id, *, owner_session_id, run_id, **_kw):
            if run_id == "r-saved":
                allow_saved.wait(timeout=2.0)
            return _saved_graph(run_id, owner_session_id, status="settled", title=f"Node {run_id}")

        app, _client = self._make_history_app(list_runs=fake_list, build_graph=fake_build, rows=40, cols=100)
        try:
            live_hud = _saved_graph("r-live", "sess-1", status="active", state="running", title="Live active node")
            with_hud(app, live_hud)
            send(app, "/dag")
            self.assertTrue(list_done.wait(timeout=2.0))
            self.assertTrue(_wait_until(lambda: (app._take_dag_history(), len(app.pager._runs) == 2)[1]))
            self.assertIn("Live active node", "\n".join(screen(app)))
            # Picker items: [Live], r-live, r-saved -> move down twice to r-saved and select before snapshot lands.
            press(app, Key(CHAR, "h"), Key(DOWN), Key(DOWN), Key(ENTER))
            loading_rows = "\n".join(screen(app))
            self.assertIn("Reading pinned run r-saved", loading_rows)
            self.assertNotIn("Live active node", loading_rows)
            self.assertEqual(app.pager.node, "")
            # Once the background reader finishes, r-saved renders cleanly.
            allow_saved.set()
            self.assertTrue(_wait_until(lambda: (
                app._take_dag_history(),
                app.pager._saved_pin is not None and app.pager._saved_pin.run_id == "r-saved",
            )[1]))
            loaded_rows = "\n".join(screen(app))
            self.assertIn("Node r-saved", loaded_rows)
            self.assertNotIn("Live active node", loaded_rows)
        finally:
            allow_saved.set()
            if app.dag_history_reader is not None:
                app.dag_history_reader.close()

    def test_saved_run_evidence_passes_owner_session_id(self) -> None:
        def fake_list(_omh, _hermes, session_id):
            return _run_list(session_id, [_run_entry("r1", "seg-old", name="Rotated", state="settled", updated_at=90.0)])

        def fake_build(_omh, _hermes, _session_id, *, owner_session_id, run_id, **_kw):
            return _saved_graph(run_id, owner_session_id, status="settled", title="Export API")

        seen_calls: list[tuple[str, str, str | None]] = []

        def fake_read_handoff(_home, _stored, selected, *, owner_session_id="", hermes_home=None):
            seen_calls.append((selected, owner_session_id, hermes_home))
            return "Rotated handoff evidence"

        app, _client = self._make_history_app(list_runs=fake_list, build_graph=fake_build, rows=40, cols=100)
        try:
            with_hud(app, None)
            with patch("omh.tui.dag_evidence.read_handoff", side_effect=fake_read_handoff):
                send(app, "/dag")
                self.assertTrue(_wait_until(lambda: (app._take_dag_history(), app.pager._saved_graph is not None)[1]))
                screen(app)
                rows = "\n".join(press(app, Key(CHAR, "e")))
                self.assertIn("Rotated handoff evidence", rows)
                self.assertTrue(seen_calls)
                self.assertEqual(seen_calls[0][1], "seg-old")
                self.assertEqual(seen_calls[0][2], "/tmp/hermes")
        finally:
            if app.dag_history_reader is not None:
                app.dag_history_reader.close()


class DagRunsPickerNavigationTests(unittest.TestCase):
    """The Runs picker's highlight through the real app: always on the screen, and always on the run it was put on."""

    def _open(self, runs: list[dict], *, rows: int = 12, cols: int = 100, live: dict | None = None):
        self.runs = runs

        def fake_list(_omh, _hermes, session_id):
            return _run_list(session_id, list(self.runs))

        def fake_build(_omh, _hermes, _session_id, *, owner_session_id, run_id, **_kw):
            return _saved_graph(run_id, owner_session_id, title=f"Task {run_id} of {owner_session_id}")

        app, _client = make_app(rows=rows, cols=cols, environ={"OMH_HOME": "/tmp/omh", "HERMES_HOME": "/tmp/hermes"})
        app.make_dag_history_reader = lambda *, clock=time.time: DagHistoryReader(
            clock=clock, list_runs=fake_list, build_graph=fake_build)
        app.stored_id = "sess-1"
        with_hud(app, live)
        send(app, "/dag")
        self.addCleanup(lambda: app.dag_history_reader.close())
        self._listed(app)
        screen(app)
        press(app, Key(CHAR, "h"))
        return app

    def _listed(self, app) -> None:
        self.assertTrue(_wait_until(lambda: (app._take_dag_history(), list(app.pager._runs) == self.runs)[1]))

    def _refresh(self, app, runs: list[dict]) -> list[str]:
        self.runs = runs
        press(app, Key(CHAR, "r"))
        self._listed(app)
        return screen(app)

    def _highlighted(self, rows: list[str]) -> str:
        """The one highlighted row on the screen, "" when there is none."""
        marked = [row for row in rows if row.startswith("> ")]
        self.assertLessEqual(len(marked), 1, rows)
        return marked[0] if marked else ""

    def _opened(self, app) -> tuple[str, str]:
        """What Enter opened: the pinned run's owner and id, once its own graph is the page."""
        press(app, Key(ENTER))
        pin = app.pager._pinned
        self.assertTrue(_wait_until(lambda: (app._take_dag_history(), app.pager._saved_pin == pin)[1]))
        rows = "\n".join(self._resized(app, 40, 100))
        self.assertIn(f"Task {pin.run_id} of {pin.owner_session_id}", rows)
        return pin.owner_session_id, pin.run_id

    @staticmethod
    def _resized(app, rows: int, cols: int) -> list[str]:
        app.terminal.screen.resize(rows, cols)
        app._on_resize()
        app._full_redraw()
        app.redraw_at = None
        return screen(app)

    @staticmethod
    def _many(count: int = 25) -> list[dict]:
        return [_run_entry(f"run-{at}", name=f"Name {at}") for at in range(count)]

    def test_the_highlight_stays_on_the_screen_and_enter_opens_it(self) -> None:
        app = self._open(self._many())
        for at in range(1, 17):
            rows = press(app, Key(DOWN))
            self.assertIn(f"(run-{at})", self._highlighted(rows))
            self.assertIn(f"dag runs · {at + 1}/25", rows[-1])
        self.assertEqual(self._opened(app), ("sess-1", "run-16"))

    def test_page_and_end_keys_and_the_wheel_move_the_highlight(self) -> None:
        app = self._open(self._many())
        for event, at in (
            (Key(PAGE_DOWN), 10), (Key(PAGE_DOWN), 20), (Key(PAGE_DOWN), 24), (Key(PAGE_UP), 14), (Key(HOME), 0),
            (Key(PAGE_UP), 0), (Key(END), 24), (Key(DOWN), 24), (Mouse(WHEEL_UP, 5, 5), 21), (Key(HOME), 0),
            (Mouse(WHEEL_DOWN, 5, 5), 3),
        ):
            with self.subTest(event=event, at=at):
                rows = press(app, event)
                self.assertIn(f"(run-{at})", self._highlighted(rows))
                self.assertIn(f"{at + 1}/25", rows[-1])
        self.assertIn("Runs · 25 saved", press(app, Key(HOME))[0], "the first run brings the header back")

    def test_a_resize_keeps_the_highlight_on_the_screen(self) -> None:
        app = self._open(self._many(), rows=24)
        press(app, *[Key(DOWN)] * 16)
        for rows, cols in ((8, 100), (4, 40), (3, 100), (30, 100), (12, 48)):
            with self.subTest(size=(rows, cols)):
                drawn = self._resized(app, rows, cols)
                self.assertTrue(self._highlighted(drawn))
                self.assertIn("17/25", drawn[-1])
        self.assertEqual(self._opened(app), ("sess-1", "run-16"))

    def test_the_highlight_follows_its_owner_and_run_through_a_refresh(self) -> None:
        # The same run id in two segments of the conversation: only the owner tells them apart.
        runs = [*self._many(15), _run_entry("run-3", "sess-0", name="Older 3")]
        app = self._open(runs)
        press(app, Key(END))
        rows = self._refresh(app, [_run_entry("run-new", name="Newest"), *runs])
        self.assertIn("Older 3", self._highlighted(rows))
        self.assertIn("17/17", rows[-1])
        rows = self._refresh(app, list(reversed(runs)))
        self.assertIn("Older 3", self._highlighted(rows))
        self.assertIn("1/16", rows[-1])
        self.assertEqual(self._opened(app), ("sess-0", "run-3"))

    def test_a_live_run_appearing_or_leaving_does_not_move_the_highlight_to_another_run(self) -> None:
        app = self._open(self._many())
        press(app, *[Key(DOWN)] * 16)
        with_hud(app, _saved_graph("run-live", status="active", state="running"))
        rows = screen(app)
        self.assertIn("(run-16)", self._highlighted(rows))
        self.assertIn("18/26", rows[-1])
        with_hud(app, _saved_graph("run-16", status="active", state="running"))
        self.assertIn("(run-16)", self._highlighted(screen(app)), "its saved row, not the live one")
        # On the live row: the same run once it is only saved, and never the next live run.
        self.assertIn("[Live]", self._highlighted(press(app, Key(HOME))))
        with_hud(app, _saved_graph("run-other", status="active", state="running"))
        self.assertIn("(run-16)", self._highlighted(screen(app)))
        press(app, Key(HOME))
        with_hud(app, _saved_graph("run-next", status="active", state="running"))
        rows = screen(app)
        self.assertEqual(self._highlighted(rows), "")
        self.assertIn("no longer listed: run-other", rows[-1])

    def test_a_highlighted_run_that_left_the_list_is_said_and_never_replaced(self) -> None:
        runs = self._many()
        app = self._open(runs)
        press(app, *[Key(DOWN)] * 16)
        without = [run for run in runs if run["run"] != "run-16"]
        rows = self._refresh(app, without)
        self.assertEqual(self._highlighted(rows), "")
        self.assertIn("dag runs · 0/24 · no longer listed: run-16", rows[-1])
        rows = press(app, Key(ENTER))
        self.assertIn("no longer listed: run-16", rows[-1], "Enter opens nothing")
        self.assertIsNone(app.dag_history_reader._pin)
        # Back in the list, it is highlighted again.
        self.assertIn("(run-16)", self._highlighted(self._refresh(app, runs)))
        # A failed read lists nothing and forgets nothing.
        self._refresh(app, [])
        self.assertIn("(run-16)", self._highlighted(self._refresh(app, runs)))
        # A key picks again from the gap: down the run now in its place, up the one above.
        self._refresh(app, without)
        self.assertIn("(run-17)", self._highlighted(press(app, Key(DOWN))))
        self.assertIn("(run-15)", self._highlighted(press(app, Key(UP))))
        # The last run leaving: up is the one above it.
        press(app, Key(END))
        self._refresh(app, without[:-1])
        self.assertIn("(run-23)", self._highlighted(press(app, Key(UP))))

    def test_esc_returns_to_the_graph_where_it_was_scrolled(self) -> None:
        app = self._open([_run_entry("r1"), *self._many()])  # r1 is the run the graph's node ids name
        press(app, Key(ENTER), *[Key(DOWN)] * 4)
        before = screen(app)
        press(app, Key(CHAR, "h"), Key(END))
        self.assertEqual(press(app, Key(ESCAPE)), before)
        # Evidence still opens on the graph and Esc still comes back to it, then closes `/dag`.
        self.assertIn("node evidence", press(app, Key(CHAR, "e"))[-1])
        self.assertEqual(press(app, Key(ESCAPE)), before)
        app._on_input(Key(ESCAPE))
        self.assertIsNone(app.pager)


if __name__ == "__main__":
    unittest.main()
