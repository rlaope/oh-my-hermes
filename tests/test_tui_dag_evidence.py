"""The real /dag command reads and renders only the selected session's node."""
from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest

from _local_package import load_local_package

load_local_package()

from omh.plugin_bundle.omh import dag_run  # noqa: E402
from omh.tui.dag_evidence import CATALOG, HANDOFF_BYTES, evidence, evidence_lines, read_handoff  # noqa: E402
from omh.tui.dag_pager import EVIDENCE_REFRESH_SECONDS, DagPager  # noqa: E402
from omh.tui.keys import CHAR, DOWN, ESCAPE, TAB, Key  # noqa: E402
from test_dag_panels import NODES, THEME  # noqa: E402
from test_tui_delegation_block import press, screen, with_hud  # noqa: E402
from test_tui_modes import make_app  # noqa: E402
from test_tui_muscle_memory import send  # noqa: E402
from _delegation_graphs import dag_export_run  # noqa: E402


def owned_graph() -> dict:
    graph = dag_export_run()
    graph["scope"] = "session"
    for node in graph["nodes"][1:]:
        node["dag_node"] = node["id"].split(":")[-1]
    return graph


def seed(home: Path, session: str, *, record_session: str | None = None) -> Path:
    record = dag_run.new_record(record_session or session, "r1", "Export", "Show evidence", NODES, time.time())
    handoff = dag_run.handoff_path(home, session, "r1", "api")
    handoff.parent.mkdir(parents=True, exist_ok=True)
    dag_run.write_run(dag_run.record_path(home, session, "r1"), record)
    handoff.write_text("# Verified export\n\n- Contract passed\n- [Build log](https://example.invalid/build)",
                       encoding="utf-8")
    handoff.with_name("ui.md").write_text("SIBLING SECRET", encoding="utf-8")
    return handoff


def text(rows) -> str:
    return "\n".join("".join(span.text for span in row) for row in rows)


class DagEvidenceImportTests(unittest.TestCase):
    def test_the_tui_loads_the_dag_record_reader_only_when_evidence_is_read(self) -> None:
        # A fresh interpreter: this process imported dag_run above.
        probe = (
            "import sys, tempfile\n"
            "import omh.tui.app\n"
            "names = ('omh.plugin_bundle.omh.dag_run', 'omh.plugin_bundle.omh.runtime_reader')\n"
            "print('after import:', [name for name in names if name in sys.modules])\n"
            "from omh.tui.dag_evidence import read_handoff\n"
            "with tempfile.TemporaryDirectory() as home:\n"
            "    print('read:', repr(read_handoff(home, '20261014_000000_aaaaaa', 'd:r1:api')))\n"
            "print('after a read:', 'omh.plugin_bundle.omh.dag_run' in sys.modules)\n"
        )
        done = subprocess.run([sys.executable, "-P", "-c", probe], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.splitlines(), ["after import: []", "read: ''", "after a read: True"])


class DagEvidenceTests(unittest.TestCase):
    def test_catalog_records_drive_the_terminal_and_reject_an_invalid_surface(self) -> None:
        message, fallback = evidence({"title": "Export API", "status": "accepted"}, "- Test passed")
        records = message["createSurface"]["components"]
        self.assertEqual(message["version"], "1.0")
        self.assertEqual(message["createSurface"]["catalogId"], CATALOG)
        self.assertEqual(records[0], {"id": "root", "component": "Card", "child": "body"})
        records[2]["text"] = "Render this record"
        rendered = text(evidence_lines(message, fallback, 80, THEME))
        self.assertIn("Render this record", rendered)
        self.assertNotIn("Export API", rendered)
        self.assertIn("─", rendered)
        for invalid in ("version", "broken-child", "foreign-component", "duplicate", "dynamic"):
            with self.subTest(invalid=invalid):
                rejected = deepcopy(message)
                bad = rejected["createSurface"]["components"]
                if invalid == "version":
                    rejected["version"] = "9.0"
                elif invalid == "broken-child":
                    bad[0]["child"] = ["body"]
                elif invalid == "foreign-component":
                    bad[2]["component"] = "Button"
                elif invalid == "duplicate":
                    bad[2]["id"] = "body"
                else:
                    bad[2]["text"] = {"@path": "/secret"}
                rendered = text(evidence_lines(rejected, fallback, 80, THEME))
                self.assertIn("Basic Catalog unavailable", rendered)
                self.assertIn("Export API", rendered)
                self.assertIn("Test passed", rendered)
                self.assertNotIn("Render this record", rendered)

    def test_nested_link_and_title_targets_are_inert_in_both_render_paths(self) -> None:
        message, fallback = evidence(
            {"title": "[Export](https://example.invalid/private)", "status": "accepted"},
            "[outer [inner](https://inner.invalid/token)](https://outer.invalid/secret)",
        )
        for surface in (message, {**message, "version": "9.0"}):
            with self.subTest(version=surface["version"]):
                rendered = text(evidence_lines(surface, fallback, 100, THEME))
                self.assertIn("Export", rendered)
                self.assertIn("outer inner", rendered)
                for target in ("example.invalid", "inner.invalid", "outer.invalid"):
                    self.assertNotIn(target, rendered)

    def test_nested_bracket_label_targets_are_inert_in_both_render_paths(self) -> None:
        message, fallback = evidence(
            {"title": "[a [b] c](https://host.invalid/title)", "status": "accepted"},
            "[a [b] c](https://host.invalid/secret)",
        )
        for surface in (message, {**message, "version": "9.0"}):
            with self.subTest(version=surface["version"]):
                rendered = text(evidence_lines(surface, fallback, 100, THEME))
                self.assertIn("a [b] c", rendered)
                self.assertNotIn("host.invalid", rendered)

    def test_escaped_backslashes_and_deep_labels_are_inert_in_both_render_paths(self) -> None:
        escaped = r"\\[Export](https://double.invalid/secret)"
        deep = "[" * 1100 + "Deep label" + "](x)" * 1100
        self.assertLess(len(deep), HANDOFF_BYTES)
        message, fallback = evidence({"title": escaped}, f"{escaped}\n\n{deep}")
        for surface in (message, {**message, "version": "9.0"}):
            with self.subTest(version=surface["version"]):
                rendered = text(evidence_lines(surface, fallback, 100, THEME))
                self.assertIn("Export", rendered)
                self.assertIn("Deep label", rendered)
                self.assertNotIn("double.invalid", rendered)
                self.assertNotIn("](x)", rendered)

    def test_malformed_link_closers_do_not_display_targets(self) -> None:
        sample = "[label\\](https://escaped.invalid/log)\n\n[cross\nline](https://split.invalid/log)"
        message, fallback = evidence({"title": "[title\\](https://title.invalid/log)"}, sample)
        for surface in (message, {**message, "version": "9.0"}):
            with self.subTest(version=surface["version"]):
                rendered = text(evidence_lines(surface, fallback, 100, THEME))
                for label in ("title", "label", "cross", "line"):
                    self.assertIn(label, rendered)
                self.assertNotIn(".invalid", rendered)

    def test_exact_record_ownership_and_bounded_regular_handoff(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            handoff = seed(home, "selected")
            seed(home, "foreign")
            seed(home, "misfiled", record_session="foreign")
            self.assertIn("Contract passed", read_handoff(home, "selected", "d:r1:api"))
            for stored, node in (("missing", "d:r1:api"), ("misfiled", "d:r1:api"),
                                 ("selected", "d:r1:../../api"), ("selected", "d:r1:unlisted"),
                                 ("selected", "d:other:api")):
                self.assertEqual(read_handoff(home, stored, node), "")
            handoff.write_bytes(b"\x1b]52;c;sneak\x07" + b"x" * HANDOFF_BYTES + b"OUTSIDE")
            clipped = read_handoff(home, "selected", "d:r1:api")
            self.assertIn("[Handoff preview clipped]", clipped)
            self.assertNotIn("OUTSIDE", clipped)
            self.assertNotIn("sneak", clipped)
            handoff.unlink()
            if hasattr(os, "mkfifo"):
                os.mkfifo(handoff)
                self.assertEqual(read_handoff(home, "selected", "d:r1:api"), "")
                handoff.unlink()
            if os.name != "nt":
                handoff.symlink_to(dag_run.handoff_path(home, "foreign", "r1", "api"))
                self.assertEqual(read_handoff(home, "selected", "d:r1:api"), "")
                handoff.unlink()
                handoff.with_name("ui.md").unlink()
                handoff.parent.rmdir()
                handoff.parent.symlink_to(dag_run.handoff_path(home, "foreign", "r1", "api").parent)
                self.assertEqual(read_handoff(home, "selected", "d:r1:api"), "")

    def test_dag_keys_refresh_the_read_and_drop_evidence_on_session_change(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            handoff = seed(home, "selected")
            app, client = make_app(rows=50, cols=100, environ={"OMH_HOME": str(home)})
            app.stored_id = "selected"
            graph = owned_graph()
            with_hud(app, graph, received_at=1)
            send(app, "/dag")
            self.assertIn("e Evidence", "\n".join(screen(app)))
            # Running node opens first; navigate back to the accepted API node.
            rows = "\n".join(press(app, Key(TAB, shift=True), Key(CHAR, "e")))
            self.assertIn("Evidence · Export API", rows)
            self.assertIn("Contract passed", rows)
            self.assertIn("Build log", rows)
            self.assertNotIn("example.invalid", rows)
            self.assertNotIn("SIBLING SECRET", rows)
            handoff.write_text("Updated evidence\n[Build log](https://example.invalid/path(foo))", encoding="utf-8")
            updated = "\n".join(press(app, Key(CHAR, "r")))
            self.assertIn("Updated evidence", updated)
            self.assertIn("Build log", updated)
            self.assertNotIn("example.invalid", updated)
            handoff.write_text("Broken [Build log](https://example.invalid/path(foo)\nnext line", encoding="utf-8")
            broken = "\n".join(press(app, Key(CHAR, "r")))
            self.assertIn("Build log", broken)
            self.assertIn("next line", broken)
            self.assertNotIn("example.invalid", broken)
            handoff.write_text("New HUD evidence", encoding="utf-8")
            with_hud(app, graph, received_at=2)
            self.assertIn("New HUD evidence", "\n".join(screen(app)))
            self.assertIn("OMH / DAG", "\n".join(press(app, Key(CHAR, "e"))))
            self.assertEqual(app.pager.node, "d:r1:api")
            press(app, Key(CHAR, "e"))
            app.stored_id = "foreign"
            rows = "\n".join(screen(app))
            self.assertIn("Evidence unavailable", rows)
            self.assertNotIn("New HUD evidence", rows)
            press(app, Key(CHAR, "q"))
            self.assertIsNone(app.pager)
            self.assertEqual(client.calls, [])
            self.assertEqual(client.answers, [])


class DagLiveEvidenceRefreshTests(unittest.TestCase):
    def _seed_attempt(self, home: Path, session: str, attempts: list[dict], handoff_text: str) -> Path:
        record = dag_run.new_record(
            session,
            "r1",
            "Export",
            "Show evidence",
            NODES,
            100.0,
            criteria=[{"id": "c1", "text": "Contract passed"}],
        )
        for row in record["nodes"]:
            if row["id"] == "api":
                row["attempts"] = attempts
        record_path = dag_run.record_path(home, session, "r1")
        record_path.parent.mkdir(parents=True, exist_ok=True)
        dag_run.write_run(record_path, record)
        handoff = dag_run.handoff_path(home, session, "r1", "api")
        handoff.parent.mkdir(parents=True, exist_ok=True)
        handoff.write_text(handoff_text, encoding="utf-8")
        return handoff

    def test_published_attempt_updates_on_monotonic_cadence_without_hud_or_keystroke(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            self._seed_attempt(
                home,
                "selected",
                [{"n": 1, "outcome": "failed", "reason": "initial check", "token": "tok1", "criteria": {"c1": "unmet"}}],
                "# Handoff v1\n\n" + "\n".join(f"- Detail line {i}" for i in range(40)),
            )
            now = [10.0]
            app, client = make_app(rows=24, cols=100, clock=lambda: now[0], environ={"OMH_HOME": str(home)})
            app.stored_id = "selected"
            graph = owned_graph()
            with_hud(app, graph, received_at=1.0)
            send(app, "/dag")
            assert isinstance(app.pager, DagPager)
            screen(app)
            rows = "\n".join(press(app, Key(TAB, shift=True), Key(CHAR, "e")))
            self.assertIn("Attempt 1", rows)
            self.assertIn("c1: unmet (#tok1)", rows)
            self.assertIn("Handoff v1", rows)
            # Scroll down and verify scroll position is preserved across live refresh.
            press(app, Key(DOWN), Key(DOWN), Key(DOWN))
            saved_top = app.pager.top
            self.assertEqual(saved_top, 3)

            # Publish attempt 2 on disk without any new HUD payload or keystroke.
            self._seed_attempt(
                home,
                "selected",
                [
                    {"n": 1, "outcome": "failed", "reason": "initial check", "token": "tok1", "criteria": {"c1": "unmet"}},
                    {"n": 2, "outcome": "accepted", "reason": "verified", "token": "tok2", "criteria": {"c1": "met"}},
                ],
                "# Handoff v2\n\n" + "\n".join(f"- Detail line {i}" for i in range(40)),
            )
            # Before cadence elapses, _read_timeout is bounded and _render_when_due does not reread.
            app.last_render = now[0]
            self.assertEqual(app.pager.evidence_due_at(), 10.0 + EVIDENCE_REFRESH_SECONDS)
            self.assertLessEqual(app._read_timeout(), EVIDENCE_REFRESH_SECONDS)
            now[0] = 10.5
            app._render_when_due()
            mid_rows = "\n".join(screen(app))
            self.assertNotIn("Attempt 2", mid_rows)
            self.assertNotIn("Handoff v2", mid_rows)

            # Once cadence elapses, _render_when_due refreshes without HUD update or keystroke.
            now[0] = 10.0 + EVIDENCE_REFRESH_SECONDS
            app._render_when_due()
            self.assertEqual(app.pager.top, saved_top)
            updated_rows = "\n".join(screen(app))
            self.assertIn("Attempt 2", updated_rows)
            self.assertIn("accepted", updated_rows)
            self.assertIn("c1: met (#tok2)", updated_rows)
            self.assertIn("Handoff v2", updated_rows)
            self.assertEqual(client.calls, [])
            self.assertEqual(client.answers, [])

    def test_no_unbounded_io_on_repaints_or_after_close_session_change_or_invalid_selection(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            self._seed_attempt(
                home,
                "selected",
                [{"n": 1, "outcome": "accepted", "token": "tok1"}],
                "Initial handoff",
            )
            now = [10.0]
            app, _client = make_app(rows=30, cols=100, clock=lambda: now[0], environ={"OMH_HOME": str(home)})
            app.stored_id = "selected"
            graph = owned_graph()
            with_hud(app, graph, received_at=1.0)
            send(app, "/dag")
            assert isinstance(app.pager, DagPager)
            screen(app)
            press(app, Key(TAB, shift=True))
            calls = 0
            orig_reader = app.pager.read_step_evidence

            def counting_reader(node: str):
                nonlocal calls
                calls += 1
                assert orig_reader is not None
                return orig_reader(node)

            app.pager.read_step_evidence = counting_reader
            press(app, Key(CHAR, "e"))
            self.assertEqual(calls, 1)

            # Repeated repaints and scroll keys within the interval do not reread.
            for t in (10.1, 10.3, 10.7, 10.9):
                now[0] = t
                app._render_when_due()
                press(app, Key(DOWN))
            self.assertEqual(calls, 1)

            # After the interval, exactly one reread occurs.
            now[0] = 11.0
            app._render_when_due()
            self.assertEqual(calls, 2)

            # Closing evidence stops timer and reads.
            press(app, Key(CHAR, "e"))
            self.assertIsNone(app.pager.evidence_due_at())
            now[0] = 20.0
            app._render_when_due()
            self.assertEqual(calls, 2)

            # Re-open evidence, then invalidate via session change -> no further reads.
            press(app, Key(CHAR, "e"))
            self.assertEqual(calls, 3)
            app.stored_id = "foreign"
            self.assertIsNone(app.pager.evidence_due_at())
            now[0] = 30.0
            rows = "\n".join(screen(app))
            self.assertIn("Evidence unavailable", rows)
            self.assertEqual(calls, 3)

            # Restore session, re-render, then close pager -> no further reads.
            app.stored_id = "selected"
            now[0] = 35.0
            app._render_when_due()
            self.assertEqual(calls, 4)
            press(app, Key(ESCAPE))  # closes evidence back to graph
            press(app, Key(ESCAPE))  # closes pager
            self.assertIsNone(app.pager)
            now[0] = 40.0
            app._render_when_due()
            self.assertEqual(calls, 4)

    def test_the_loop_waits_for_and_renders_on_the_evidence_deadline_alone(self) -> None:
        # Review on #3351: with the cadence equal to IDLE_READ_SECONDS and the tree's clock ticking, the app's
        # wiring (`_read_timeout`, `_render_when_due`) went untested. A shorter cadence and a settled graph leave the
        # evidence deadline as the only thing due.
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            self._seed_attempt(home, "selected", [{"n": 1, "outcome": "accepted", "token": "tok1"}], "Settled v1")
            now = [20.0]
            app, client = make_app(rows=30, cols=100, clock=lambda: now[0], environ={"OMH_HOME": str(home)})
            app.stored_id = "selected"
            settled_graph = owned_graph()
            settled_graph["status"] = "settled"
            with_hud(app, settled_graph, received_at=5.0)
            self.assertTrue(app._open_dag_evidence("d:r1:api"))
            assert isinstance(app.pager, DagPager)
            app.pager.evidence_refresh_seconds = 0.25
            screen(app)
            app.dirty, app.last_render, app.tree_state = False, now[0], None
            self.assertAlmostEqual(app._read_timeout(), 0.25, places=3)
            self._seed_attempt(home, "selected", [{"n": 1, "outcome": "accepted", "token": "tok1"},
                                                  {"n": 2, "outcome": "accepted", "token": "tok2"}], "Settled v2")
            now[0] = 20.25
            app._render_when_due()
            self.assertEqual(app.last_render, 20.25)  # rendered for the evidence deadline, nothing else was due
            self.assertIn("Settled v2", "\n".join(app.terminal.screen.lines()))
            self.assertEqual(client.calls, [])

    def test_a_node_that_leaves_the_graph_stops_the_timer_instead_of_spinning(self) -> None:
        # Review on #3351: the unavailable-node draw clears the read stamp, so without the node check in
        # `evidence_due_at` the deadline would be "now" forever and the read loop would wait 0 s.
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            self._seed_attempt(home, "selected", [{"n": 1, "outcome": "accepted", "token": "tok1"}], "v1")
            now = [10.0]
            app, _client = make_app(rows=30, cols=100, clock=lambda: now[0], environ={"OMH_HOME": str(home)})
            app.stored_id = "selected"
            with_hud(app, owned_graph(), received_at=1.0)
            send(app, "/dag")
            assert isinstance(app.pager, DagPager)
            screen(app)
            press(app, Key(TAB, shift=True), Key(CHAR, "e"))
            self.assertEqual(app.pager.evidence_due_at(), 10.0 + EVIDENCE_REFRESH_SECONDS)
            graph = owned_graph()
            graph["nodes"] = [node for node in graph["nodes"] if not str(node.get("id")).endswith(":api")]
            with_hud(app, graph, received_at=2.0)
            now[0] = 12.0
            self.assertIn("Evidence unavailable", "\n".join(screen(app)))
            self.assertIsNone(app.pager.evidence_due_at())
            self.assertFalse(app.pager.evidence_due())
            app.tree_state, app.last_render = None, now[0]
            self.assertGreater(app._read_timeout(), 0.0)

    def test_non_positive_refresh_interval_never_creates_poll_loop(self) -> None:
        pager = DagPager(
            "delegation graph",
            payload=lambda: {"delegation_graph": owned_graph()},
            node="d:r1:api",
            initial_evidence=True,
            evidence_refresh_seconds=0.0,
        )
        self.assertIsNone(pager.evidence_due_at())
        self.assertFalse(pager.evidence_due())

    def test_direct_evidence_and_settled_view_refresh_without_hud_or_keystroke(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            self._seed_attempt(
                home,
                "selected",
                [{"n": 1, "outcome": "accepted", "token": "tok1"}],
                "Settled v1",
            )
            now = [20.0]
            app, client = make_app(rows=30, cols=100, clock=lambda: now[0], environ={"OMH_HOME": str(home)})
            app.stored_id = "selected"
            settled_graph = owned_graph()
            settled_graph["status"] = "settled"
            with_hud(app, settled_graph, received_at=5.0)
            self.assertTrue(app._open_dag_evidence("d:r1:api"))
            assert isinstance(app.pager, DagPager)
            first_rows = "\n".join(screen(app))
            self.assertIn("Settled v1", first_rows)
            self.assertEqual(app.pager.evidence_due_at(), 20.0 + EVIDENCE_REFRESH_SECONDS)
            app.last_render = now[0]
            self.assertAlmostEqual(app._read_timeout(), EVIDENCE_REFRESH_SECONDS, places=3)

            self._seed_attempt(
                home,
                "selected",
                [
                    {"n": 1, "outcome": "accepted", "token": "tok1"},
                    {"n": 2, "outcome": "accepted", "token": "tok2"},
                ],
                "Settled v2",
            )
            now[0] = 20.0 + EVIDENCE_REFRESH_SECONDS
            app._render_when_due()
            second_rows = "\n".join(screen(app))
            self.assertIn("Attempt 2", second_rows)
            self.assertIn("Settled v2", second_rows)
            press(app, Key(ESCAPE))
            self.assertIsNone(app.pager)
            self.assertEqual(client.calls, [])
