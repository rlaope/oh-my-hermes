"""Regression tests for Lane A `/dag` persisted run history, async reader, and Runs picker."""

from __future__ import annotations

import threading
import time
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from _delegation_graphs import dag_export_run, owner_mock  # noqa: E402
from omh.tui.dag_history import (  # noqa: E402
    DagHistoryContext,
    DagHistoryReader,
    DagRunPin,
)
from omh.tui.dag_pager import DagPager  # noqa: E402
from omh.tui.keys import CHAR, DOWN, ENTER, ESCAPE, UP, Key  # noqa: E402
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
            return {
                "status": "ok",
                "error": "",
                "omh_home": "/tmp/omh",
                "canonical_root": "/tmp/hermes",
                "session_id": session_id,
                "runs": [_run_entry("r1"), _run_entry("r2"), _run_entry("r3")],
                "runs_truncated": False,
            }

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
            return {
                "status": "ok",
                "error": "",
                "omh_home": "/tmp/omh",
                "canonical_root": "/tmp/hermes",
                "session_id": session_id,
                "runs": [_run_entry("r1")],
                "runs_truncated": False,
            }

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
            return {
                "status": "ok",
                "error": "",
                "omh_home": "/tmp/omh",
                "canonical_root": "/tmp/hermes",
                "session_id": session_id,
                "runs": [_run_entry("r1")],
                "runs_truncated": False,
            }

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
            return {
                "status": "ok",
                "error": "",
                "omh_home": "/tmp/omh",
                "canonical_root": "/tmp/hermes",
                "session_id": session_id,
                "runs": [
                    _run_entry("r-active", "sess-1", name="Active run", state="running", active=True, updated_at=50.0),
                    _run_entry("r-old", "sess-0", name="Older settled", state="settled", active=False, updated_at=100.0),
                ],
                "runs_truncated": False,
            }

        def fake_build(_omh, _hermes, _session_id, *, owner_session_id, run_id, **_kw):
            return _saved_graph(run_id, owner_session_id, status="settled", title=f"Task {run_id}")

        app, _client = self._make_history_app(list_runs=fake_list, build_graph=fake_build, rows=40, cols=100)
        try:
            with_hud(app, None)
            send(app, "/dag")
            self.assertIsInstance(app.pager, DagPager)
            self.assertTrue(_wait_until(lambda: (app._take_dag_history(), app.pager._saved_graph is not None)[1]))
            rows = "\n".join(screen(app))
            self.assertIn("Saved run", rows)
            self.assertIn("Task r-active", rows)
            self.assertIn("h Runs", rows)
        finally:
            if app.dag_history_reader is not None:
                app.dag_history_reader.close()

    def test_runs_picker_narrow_hint_navigation_and_escapability(self) -> None:
        def fake_list(_omh, _hermes, session_id):
            return {
                "status": "ok",
                "error": "",
                "omh_home": "/tmp/omh",
                "canonical_root": "/tmp/hermes",
                "session_id": session_id,
                "runs": [
                    _run_entry("r1", "sess-1", name="First run", state="settled", updated_at=200.0),
                    _run_entry("r2", "sess-0", name="Second run", state="settled", updated_at=100.0),
                ],
                "runs_truncated": False,
            }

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
            self.assertIn("First run", picker_rows)
            self.assertIn("Second run", picker_rows)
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
                return {
                    "status": "ok",
                    "error": "",
                    "omh_home": "/tmp/omh",
                    "canonical_root": "/tmp/hermes",
                    "session_id": session_id,
                    "runs": [],
                    "runs_truncated": False,
                }
            return {
                "status": "ok",
                "error": "",
                "omh_home": "/tmp/omh",
                "canonical_root": "/tmp/hermes",
                "session_id": session_id,
                "runs": [_run_entry("r1", "sess-1", name="One", state="settled", updated_at=90.0)],
                "runs_truncated": False,
            }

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
            self.assertIn("Last seen", rows)
            self.assertIn("Kept node", rows)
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
            return {"status": "ok", "error": "", "omh_home": "/tmp/omh", "canonical_root": "/tmp/hermes",
                    "session_id": session_id, "runs": [], "runs_truncated": False}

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
            self.assertIn("[cancelled] [pruned >24h]", row)
            self.assertIn("2h 00m ago", row)
            self.assertLessEqual(cell_width(row), 60)
        finally:
            if app.dag_history_reader is not None:
                app.dag_history_reader.close()

    def test_pinned_selection_loading_does_not_fall_back_to_unpinned_live_hud(self) -> None:
        allow_saved = threading.Event()
        list_done = threading.Event()

        def fake_list(_omh, _hermes, session_id):
            list_done.set()
            return {
                "status": "ok",
                "error": "",
                "omh_home": "/tmp/omh",
                "canonical_root": "/tmp/hermes",
                "session_id": session_id,
                "runs": [
                    _run_entry("r-live", "sess-1", name="Live run", state="running", active=True, updated_at=200.0),
                    _run_entry("r-saved", "sess-0", name="Saved run", state="settled", active=False, updated_at=100.0),
                ],
                "runs_truncated": False,
            }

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
            return {
                "status": "ok",
                "error": "",
                "omh_home": "/tmp/omh",
                "canonical_root": "/tmp/hermes",
                "session_id": session_id,
                "runs": [_run_entry("r1", "seg-old", name="Rotated", state="settled", updated_at=90.0)],
                "runs_truncated": False,
            }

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


if __name__ == "__main__":
    unittest.main()
