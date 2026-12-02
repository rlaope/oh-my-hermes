"""Focused tests for Vertical 2 (/dag Lane B exact attempt-scoped step evidence)."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest

from _local_package import load_local_package

load_local_package()

from _delegation_graphs import graph as make_graph, lane, root  # noqa: E402
from _delegation_state import PARENT, homes  # noqa: E402
from omh.plugin_bundle.omh import dag_run  # noqa: E402
from omh.tui.dag_evidence import (  # noqa: E402
    StepEvidence,
    evidence,
    evidence_lines,
    read_step_evidence,
)
from omh.tui.dag_pager import DagPager  # noqa: E402
from omh.tui.keys import CHAR, DOWN, ENTER, ESCAPE, UP, Key  # noqa: E402
from omh.tui.theme import DEFAULT_THEME  # noqa: E402
from test_dag_panels import NODES as SAMPLE_NODES, THEME  # noqa: E402
from test_tui_agent_view import agent_event  # noqa: E402
from test_tui_delegation_block import press, screen, with_hud  # noqa: E402
from test_tui_modes import make_app  # noqa: E402
from test_tui_muscle_memory import send  # noqa: E402

SOL = "gpt-6.1-sol"
KIMI = "kimi-k3-ultrafast"


def _rendered(rows) -> str:
    return "\n".join("".join(span.text for span in row) for row in rows)


def _seed_record(
    omh_home: Path,
    session_id: str,
    run_id: str = "r1",
    *,
    node_id: str = "api",
    criteria: list[dict[str, str]] | None = None,
    attempts: list[object] | None = None,
    handoff_text: str = "# Export API\n\n- Contract passed\n- [Build log](https://example.invalid/build)",
) -> Path:
    record = dag_run.new_record(
        session_id,
        run_id,
        "Export",
        "Ship step evidence",
        SAMPLE_NODES,
        time.time(),
        criteria=criteria,
    )
    if attempts is not None:
        for row in record["nodes"]:
            if row["id"] == node_id:
                row["attempts"] = attempts
    record_path = dag_run.record_path(omh_home, session_id, run_id)
    record_path.parent.mkdir(parents=True, exist_ok=True)
    dag_run.write_run(record_path, record)
    handoff = dag_run.handoff_path(omh_home, session_id, run_id, node_id)
    handoff.parent.mkdir(parents=True, exist_ok=True)
    handoff.write_text(handoff_text, encoding="utf-8")
    return handoff


def _tree_hud_graph(
    run_id: str = "r1",
    *,
    owner_session_id: str = "",
    api_state: str = "done",
    api_status: str = "accepted",
    api_pruned: bool = False,
    api_unchecked: bool = False,
    verify_parked: bool = False,
) -> dict:
    api_node = lane(
        f"d:{run_id}:api",
        "Export API",
        "quick",
        KIMI,
        "low",
        api_state,
        elapsed=32,
        order=1,
        group="layer 1",
        status=api_status,
    )
    api_node.update(dag_node="api", dag_origin="define")
    if api_pruned:
        api_node["ledger_pruned"] = True
        api_node["child_telemetry"] = "Unavailable (ledger pruned >24h)"
    if api_unchecked:
        api_node["handoff_checked"] = False
        api_node["status"] = "handoff not checked"
    ui_node = lane(
        f"d:{run_id}:ui",
        "Export UI",
        "deep",
        SOL,
        "high",
        "running",
        elapsed=12,
        order=2,
        group="layer 2",
        status="running",
    )
    ui_node.update(dag_node="ui", dag_origin="define", session_tail="bbbb2222")
    verify_node = lane(
        f"d:{run_id}:verify",
        "Verify export",
        "deep",
        SOL,
        "high",
        "waiting",
        order=3,
        group="layer 3",
        status="parked" if verify_parked else "waiting",
        waits=2,
    )
    verify_node.update(dag_node="verify", dag_origin="define")
    if verify_parked:
        verify_node["parked"] = True
        verify_node["park_handle"] = "ci:run-1"
    built = [root(SOL, "high"), api_node, ui_node, verify_node]
    edges = [
        ("root", f"d:{run_id}:api", "dispatch"),
        (f"d:{run_id}:api", f"d:{run_id}:ui", "depends_on"),
        (f"d:{run_id}:ui", f"d:{run_id}:verify", "depends_on"),
    ]
    g = make_graph(built, edges, name="Export", source="dag")
    g["scope"] = "session"
    g["dag_run"] = run_id
    if owner_session_id:
        g["owner_session_id"] = owner_session_id
    return g


class LaneBLazyImportTests(unittest.TestCase):
    def test_step_evidence_reader_stays_lazy_until_called(self) -> None:
        probe = (
            "import sys, tempfile\n"
            "import omh.tui.app\n"
            "mods = ('omh.plugin_bundle.omh.dag_run', 'omh.coding.verification_receipts')\n"
            "print('after import:', [m for m in mods if m in sys.modules])\n"
            "from omh.tui.dag_evidence import read_step_evidence\n"
            "with tempfile.TemporaryDirectory() as home:\n"
            "    print('read:', read_step_evidence(home, 's1', 'd:r1:api'))\n"
            "print('after read:', 'omh.plugin_bundle.omh.dag_run' in sys.modules)\n"
        )
        done = subprocess.run([sys.executable, "-P", "-c", probe], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.splitlines(), ["after import: []", "read: None", "after read: True"])


class LaneBStepEvidenceAndReceiptTests(unittest.TestCase):
    def test_three_tier_parity_in_basic_catalog_and_markdown_fallback(self) -> None:
        with TemporaryDirectory() as tmp:
            root_dir = Path(tmp).resolve()
            omh_home = root_dir / "omh"
            hermes_home = root_dir / "hermes"
            _seed_record(
                omh_home,
                "sess-1",
                "r1",
                node_id="api",
                criteria=[{"id": "c1", "text": "API schema matches spec"}],
                attempts=[
                    {
                        "n": 1,
                        "outcome": "accepted",
                        "reason": "tests passed",
                        "token": "tok999",
                        "handoff_checked": True,
                        "criteria": {"c1": "met"},
                    }
                ],
            )
            step = read_step_evidence(omh_home, "sess-1", "d:r1:api", hermes_home=hermes_home)
            self.assertIsInstance(step, StepEvidence)
            assert step is not None
            self.assertEqual((step.owner_session_id, step.run_id, step.node_id), ("sess-1", "r1", "api"))
            self.assertEqual(step.receipt_status, "not_emitted")
            node = {"id": "d:r1:api", "dag_node": "api", "title": "Export API", "state": "done", "status": "accepted", "role": "implement"}
            message, fallback = evidence(node, step.handoff, step=step)
            for label in ("Basic Catalog", "Markdown fallback"):
                surface = message if label == "Basic Catalog" else {**message, "version": "9.0"}
                rendered = _rendered(evidence_lines(surface, fallback, 100, THEME))
                with self.subTest(path=label):
                    self.assertIn("Worker lifecycle", rendered)
                    self.assertIn("sess-1", rendered)
                    self.assertIn("Attempt 1", rendered)
                    self.assertIn("Attempt criteria", rendered)
                    self.assertIn("self-reported attempt prose, not structured receipt proof", rendered)
                    self.assertIn("c1: met (#tok999)", rendered)
                    self.assertIn("Structured receipts", rendered)
                    self.assertIn("Unavailable / Not emitted", rendered)
                    self.assertIn("Unverified", rendered)
                    self.assertIn("Diff unavailable · no attempt revision endpoints recorded", rendered)
                    self.assertIn("Handoff", rendered)
                    self.assertIn("Node-level mutable handoff (not bound to an attempt; may be from an earlier attempt)", rendered)
                    self.assertIn("Contract passed", rendered)
                    self.assertNotIn("example.invalid", rendered)

    def test_structured_receipts_stay_unverified_even_with_invented_fields(self) -> None:
        with TemporaryDirectory() as tmp:
            root_dir = Path(tmp).resolve()
            omh_home = root_dir / "omh"
            hermes_home = root_dir / "hermes"
            receipt_key = "a" * 64
            receipt_file = omh_home / "coding" / "verification-receipts" / f"{receipt_key}.json"
            receipt_file.parent.mkdir(parents=True, exist_ok=True)
            receipt_file.write_text(json.dumps({
                "schema_version": "verification_receipt/v1",
                "receipt_key": receipt_key,
                "status": "passed",
                "revision": "rev-1",
            }), encoding="utf-8")
            _seed_record(
                omh_home,
                "sess-1",
                "r1",
                node_id="api",
                attempts=[{
                    "n": 1,
                    "outcome": "accepted",
                    "token": "t1",
                    "verification_receipts": [{"receipt_key": receipt_key, "revision": "rev-1"}],
                    "receipt_refs": [{"receipt_key": receipt_key, "revision": "rev-1"}],
                }],
            )
            step = read_step_evidence(omh_home, "sess-1", "d:r1:api", hermes_home=hermes_home)
            assert step is not None
            self.assertEqual(step.receipt_status, "not_emitted")
            node = {"id": "d:r1:api", "dag_node": "api", "title": "Export API", "state": "done", "status": "accepted"}
            rendered = _rendered(evidence_lines(*evidence(node, step.handoff, step=step), 100, THEME))
            self.assertIn("Receipts: Unverified (not emitted)", rendered)
            self.assertIn("Unavailable / Not emitted · Unverified", rendered)
            self.assertNotIn("Verified · passed", rendered)

    def test_malformed_latest_attempt_fails_closed_without_backfilling_prior_criteria(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home = Path(tmp).resolve() / "omh"
            node = {"id": "d:r1:api", "dag_node": "api", "title": "Export API", "state": "done"}

            # 1. Non-mapping latest attempt must not fall back to earlier mapping attempt.
            _seed_record(
                omh_home,
                "sess-1",
                "r1",
                node_id="api",
                criteria=[{"id": "c1", "text": "Schema verified"}],
                attempts=[
                    {"n": 1, "outcome": "accepted", "token": "old111", "criteria": {"c1": "met"}},
                    "corrupt-latest-attempt",
                ],
            )
            corrupt = read_step_evidence(omh_home, "sess-1", "d:r1:api")
            assert corrupt is not None
            self.assertEqual(corrupt.attempt_count, 2)
            self.assertEqual(corrupt.attempt_n, 0)
            self.assertEqual(corrupt.token, "")
            self.assertEqual(corrupt.attempt_criteria, ())
            corrupt_text = _rendered(evidence_lines(*evidence(node, corrupt.handoff, step=corrupt), 100, THEME))
            self.assertIn("Attempt unavailable of 2 (malformed latest attempt)", corrupt_text)
            self.assertIn("Not recorded for this attempt", corrupt_text)
            self.assertNotIn("old111", corrupt_text)
            self.assertNotIn("c1: met", corrupt_text)

            # 2. Missing token or invalid boolean attempt number fails closed for criteria.
            for bad_latest in (
                {"n": 2, "outcome": "accepted", "token": "   ", "criteria": {"c1": "met"}},
                {"n": True, "outcome": "accepted", "token": "tok2", "criteria": {"c1": "met"}},
            ):
                _seed_record(
                    omh_home,
                    "sess-1",
                    "r1",
                    node_id="api",
                    criteria=[{"id": "c1", "text": "Schema verified"}],
                    attempts=[bad_latest],
                )
                bad = read_step_evidence(omh_home, "sess-1", "d:r1:api")
                assert bad is not None
                self.assertEqual(bad.attempt_criteria, ())
                bad_text = _rendered(evidence_lines(*evidence(node, bad.handoff, step=bad), 100, THEME))
                self.assertIn("Not recorded for this attempt", bad_text)
                self.assertNotIn("c1: met", bad_text)

            # 3. Undeclared criterion IDs are never shown.
            _seed_record(
                omh_home,
                "sess-1",
                "r1",
                node_id="api",
                criteria=[{"id": "c1", "text": "Schema verified"}],
                attempts=[{"n": 1, "outcome": "accepted", "token": "tok1", "criteria": {"c1": "met", "undeclared": "met"}}],
            )
            declared_only = read_step_evidence(omh_home, "sess-1", "d:r1:api")
            assert declared_only is not None
            self.assertEqual(declared_only.attempt_criteria, (("c1", "met"),))
            declared_text = _rendered(evidence_lines(*evidence(node, declared_only.handoff, step=declared_only), 100, THEME))
            self.assertIn("c1: met (#tok1)", declared_text)
            self.assertNotIn("undeclared", declared_text)

    def test_latest_attempt_criteria_and_token_only_ignores_prior_attempt_and_handoff_prose(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home = Path(tmp).resolve() / "omh"
            _seed_record(
                omh_home,
                "sess-1",
                "r1",
                node_id="api",
                criteria=[{"id": "c1", "text": "Schema verified"}],
                attempts=[
                    {"n": 1, "outcome": "failed", "reason": "stale", "token": "old111", "criteria": {"c1": "met"}},
                    {"n": 2, "outcome": "accepted", "reason": "retried", "token": "new222"},
                ],
                handoff_text="CRITERION c1 #new222: met - fabricated prose claim",
            )
            step = read_step_evidence(omh_home, "sess-1", "d:r1:api")
            assert step is not None
            self.assertEqual(step.attempt_n, 2)
            self.assertEqual(step.attempt_count, 2)
            self.assertEqual(step.token, "new222")
            self.assertEqual(step.attempt_criteria, ())
            rendered = _rendered(evidence_lines(
                *evidence({"id": "d:r1:api", "dag_node": "api", "title": "Export API", "state": "done"}, step.handoff, step=step),
                100,
                THEME,
            ))
            self.assertIn("Attempt 2 of 2", rendered)
            self.assertNotIn("old111", rendered)
            self.assertIn("Not recorded for this attempt (#new222)", rendered)
            self.assertNotIn("c1: met", rendered)

    def test_rotated_segment_ownership_authenticates_and_rejects_foreign_segment(self) -> None:
        with homes() as home:
            home.session("seg-old", SOL)
            home.rotate("seg-old", PARENT, at=10.0)
            home.session("foreign-chat", SOL)
            _seed_record(
                home.omh,
                "seg-old",
                "r1",
                node_id="api",
                attempts=[{"n": 1, "outcome": "accepted", "token": "seg1", "handoff_checked": True}],
                handoff_text="Rotated owner handoff body",
            )
            _seed_record(
                home.omh,
                "foreign-chat",
                "r1",
                node_id="api",
                attempts=[{"n": 1, "outcome": "accepted", "token": "for1"}],
                handoff_text="FOREIGN SECRET",
            )
            ok = read_step_evidence(
                home.omh, PARENT, "d:r1:api", owner_session_id="seg-old", hermes_home=home.hermes,
            )
            assert ok is not None
            self.assertEqual(ok.owner_session_id, "seg-old")
            self.assertIn("Rotated owner handoff body", ok.handoff)
            self.assertIsNone(read_step_evidence(
                home.omh, PARENT, "d:r1:api", owner_session_id="foreign-chat", hermes_home=home.hermes,
            ))
            self.assertIsNone(read_step_evidence(
                home.omh, PARENT, "d:r1:api", owner_session_id="seg-old", hermes_home=None,
            ))

    def test_pruned_ledger_and_unchecked_handoff_warnings_and_narrow_60_cols(self) -> None:
        with TemporaryDirectory() as tmp:
            omh_home = Path(tmp).resolve() / "omh"
            _seed_record(
                omh_home,
                "sess-1",
                "r1",
                node_id="api",
                criteria=[{"id": "c1", "text": "Contract verified"}],
                attempts=[
                    {
                        "n": 1,
                        "outcome": "accepted",
                        "reason": "accepted without read",
                        "token": "chk0",
                        "handoff_checked": False,
                        "handoff_unread": "handoff_root_external",
                        "criteria": {"c1": "unobserved"},
                    }
                ],
                handoff_text="",
            )
            step = read_step_evidence(omh_home, "sess-1", "d:r1:api")
            assert step is not None
            node = {
                "id": "d:r1:api",
                "dag_node": "api",
                "title": "Export API",
                "state": "done",
                "status": "handoff not checked",
                "role": "implement",
                "ledger_pruned": True,
                "child_telemetry": "Unavailable (ledger pruned >24h)",
                "handoff_checked": False,
            }
            rendered = _rendered(evidence_lines(*evidence(node, step.handoff, step=step), 60, THEME))
            for expected in (
                "Worker lifecycle",
                "Unavailable (ledger pruned >24h)",
                "handoff_checked: false",
                "Attempt criteria",
                "Structured receipts",
                "Unverified",
                "Handoff",
            ):
                self.assertIn(expected, rendered)
            # Also verify pager footer fits cleanly at 60 cols.
            pager = DagPager(
                "delegation graph",
                payload=lambda: {"delegation_graph": _tree_hud_graph(api_pruned=True, api_unchecked=True)},
                node="d:r1:api",
                initial_evidence=True,
                read_step_evidence=lambda n: step,
            )
            _lines, _pos = pager._page(60, 24, DEFAULT_THEME)
            footer_text = _rendered(pager.footer("1-10/20", DEFAULT_THEME))
            self.assertIn("Esc Back", footer_text)
            self.assertIn("node evidence", footer_text)


def _close_history_reader(app) -> None:
    """Close the app's `/dag` history reader and wait for its thread, so nothing holds the test home's files open."""
    reader = app.dag_history_reader
    if reader is None:
        return
    reader.close()
    thread = getattr(reader, "_thread", None)
    if thread is not None:
        thread.join(timeout=5)


class LaneBBottomTreeNavigationTests(unittest.TestCase):
    def _setup_app(self, tmp_dir: str, *, verify_parked: bool = False):
        omh_home = Path(tmp_dir).resolve() / "omh"
        record = dag_run.new_record(
            "sess-1",
            "r1",
            "Export",
            "Ship step evidence",
            SAMPLE_NODES,
            time.time(),
            criteria=[{"id": "c1", "text": "Schema exported"}],
        )
        for row in record["nodes"]:
            if row["id"] == "api":
                row["attempts"] = [
                    {
                        "n": 1,
                        "outcome": "accepted",
                        "reason": "api complete",
                        "token": "tok1",
                        "handoff_checked": True,
                        "criteria": {"c1": "met"},
                    }
                ]
            elif row["id"] == "ui":
                row["attempts"] = [{"n": 1, "outcome": "", "token": "tok2"}]
        record_path = dag_run.record_path(omh_home, "sess-1", "r1")
        record_path.parent.mkdir(parents=True, exist_ok=True)
        dag_run.write_run(record_path, record)
        api_handoff = dag_run.handoff_path(omh_home, "sess-1", "r1", "api")
        api_handoff.parent.mkdir(parents=True, exist_ok=True)
        api_handoff.write_text("# API Handoff\n\n- Exported JSON schema", encoding="utf-8")
        ui_handoff = dag_run.handoff_path(omh_home, "sess-1", "r1", "ui")
        ui_handoff.write_text("UI in progress handoff", encoding="utf-8")
        app, client = make_app(
            busy=True,
            rows=40,
            cols=100,
            clock=lambda: 10.0,
            environ={"OMH_HOME": str(omh_home)},
        )
        app.stored_id = "sess-1"
        with_hud(app, _tree_hud_graph(verify_parked=verify_parked), received_at=10.0)
        agent_event(
            app,
            "start",
            "sa-ui",
            goal="Export UI [dag:r1/ui]",
            model=SOL,
            child_session_id="20261022_134612_bbbb2222",
            tool_count=0,
        )
        screen(app)
        return app, client

    def test_settled_tree_enter_opens_evidence_and_preserves_draft_with_zero_rpcs(self) -> None:
        with TemporaryDirectory() as tmp:
            app, client = self._setup_app(tmp)
            app._on_input(Key(DOWN))  # lands on running node d:r1:ui
            self.assertEqual(app.tree_selected, "d:r1:ui")
            # Move up past layer:layer 2 to layer 1's inline settled node d:r1:api (no live Roster Agent)
            for _ in range(4):
                if app.tree_selected == "d:r1:api":
                    break
                app._on_input(Key(UP))
            self.assertEqual(app.tree_selected, "d:r1:api")
            # Preserved composer draft across direct evidence open/close
            app.composer.text = "keep this draft"
            app._on_input(Key(ENTER))
            self.assertIsInstance(app.pager, DagPager)
            rows = "\n".join(screen(app))
            self.assertIn("Evidence · Export API", rows)
            self.assertIn("Worker lifecycle", rows)
            self.assertIn("Attempt criteria", rows)
            self.assertIn("c1: met (#tok1)", rows)
            self.assertIn("Unavailable / Not emitted", rows)
            self.assertIn("Exported JSON schema", rows)
            self.assertEqual(client.calls, [])
            app._on_input(Key(ESCAPE))
            self.assertIsNone(app.pager)
            self.assertEqual(app.composer.text, "keep this draft")
            self.assertEqual(client.calls, [])

    def test_running_enter_keeps_agent_open_and_e_opens_evidence(self) -> None:
        with TemporaryDirectory() as tmp:
            app, client = self._setup_app(tmp)
            app._on_input(Key(DOWN))
            self.assertEqual(app.tree_selected, "d:r1:ui")
            # `e` on an in-roster node opens Evidence directly with zero RPCs
            app._on_input(Key(CHAR, "e"))
            self.assertIsInstance(app.pager, DagPager)
            rows = "\n".join(screen(app))
            self.assertIn("Evidence · Export UI", rows)
            self.assertIn("UI in progress handoff", rows)
            self.assertEqual(client.calls, [])
            app._on_input(Key(CHAR, "q"))
            self.assertIsNone(app.pager)
            # `Enter` on the same in-roster node keeps existing session.resume behavior
            app._on_input(Key(ENTER))
            self.assertIsNone(app.pager)
            self.assertTrue(client.calls)
            self.assertEqual(client.calls[-1][0], "session.resume")

    def test_parked_and_waiting_nodes_do_not_open_evidence_on_enter_or_show_needs_you(self) -> None:
        with TemporaryDirectory() as tmp:
            app, client = self._setup_app(tmp, verify_parked=True)
            app._on_input(Key(DOWN))  # d:r1:ui
            for _ in range(4):
                if app.tree_selected == "d:r1:verify":
                    break
                app._on_input(Key(DOWN))
            self.assertEqual(app.tree_selected, "d:r1:verify")
            tree_screen = "\n".join(screen(app))
            self.assertNotIn("Needs you", tree_screen)
            app._on_input(Key(ENTER))
            self.assertIsNone(app.pager)
            self.assertEqual(client.calls, [])

    def test_settled_node_left_click_opens_evidence_with_zero_rpcs(self) -> None:
        from test_tui_agent_mouse import click, row_of, settled

        with TemporaryDirectory() as tmp:
            app, client = self._setup_app(tmp)
            settled(app)
            app._on_input(Key(DOWN))
            click(app, 10, row_of(app, "Export API"))
            self.assertIsInstance(app.pager, DagPager)
            rows = "\n".join(screen(app))
            self.assertIn("Evidence · Export API", rows)
            self.assertEqual(client.calls, [])
            app._on_input(Key(ESCAPE))
            self.assertIsNone(app.pager)

    def test_retired_settled_run_evidence_stays_reachable_via_dag_slash_command(self) -> None:
        with homes() as home:
            home.session("sess-1", SOL)
            _seed_record(
                home.omh,
                "sess-1",
                "r1",
                node_id="api",
                attempts=[{"n": 1, "outcome": "accepted", "token": "tok1"}],
                handoff_text="Settled /dag handoff",
            )
            app, client = make_app(
                busy=False,
                rows=40,
                cols=100,
                environ={"OMH_HOME": str(home.omh), "HERMES_HOME": str(home.hermes)},
            )
            app.stored_id = "sess-1"
            with_hud(app, {"status": "inactive", "reason": "settled", "scope": "session"}, received_at=5.0)
            try:
                send(app, "/dag")
                self.assertIsInstance(app.pager, DagPager)
                assert app.dag_history_reader is not None
                app.dag_history_reader.poll_once()
                app._take_dag_history()
                screen(app)
                rows = "\n".join(press(app, Key(CHAR, "e")))
                self.assertIn("Evidence · Export API", rows)
                self.assertIn("Settled /dag handoff", rows)
                self.assertEqual(client.calls, [])
            finally:
                # `/dag` started the real history reader's thread, which reads this home's state.db. Close it and wait
                # for the thread inside `homes()`: Windows cannot delete a state.db that thread still has open
                # (WinError 32), which failed this test on test-windows shards of unrelated PRs.
                _close_history_reader(app)

    def test_direct_evidence_freezes_graph_against_different_owner_or_run_hud_update(self) -> None:
        with homes() as home:
            home.session("seg-old", SOL)
            home.rotate("seg-old", "seg-new", at=10.0)
            home.rotate("seg-new", PARENT, at=20.0)
            _seed_record(
                home.omh,
                "seg-old",
                "r1",
                node_id="api",
                attempts=[{"n": 1, "outcome": "accepted", "token": "oldtok"}],
                handoff_text="Old owner r1 handoff",
            )
            _seed_record(
                home.omh,
                "seg-new",
                "r1",
                node_id="api",
                attempts=[{"n": 1, "outcome": "accepted", "token": "newtok"}],
                handoff_text="DIFFERENT OWNER SECRET",
            )
            app, client = make_app(
                busy=True,
                rows=40,
                cols=100,
                clock=lambda: 10.0,
                environ={"OMH_HOME": str(home.omh), "HERMES_HOME": str(home.hermes)},
            )
            app.stored_id = PARENT
            with_hud(app, _tree_hud_graph(run_id="r1", owner_session_id="seg-old"), received_at=10.0)
            screen(app)
            self.assertTrue(app._open_dag_evidence("d:r1:api"))
            rows = "\n".join(screen(app))
            self.assertIn("Old owner r1 handoff", rows)
            self.assertIn("seg-old", rows)

            # Background HUD update with same node key under a different owner or run must not replace it.
            with_hud(app, _tree_hud_graph(run_id="r1", owner_session_id="seg-new"), received_at=20.0)
            rows_after_owner = "\n".join(press(app, Key(CHAR, "r")))
            self.assertIn("Old owner r1 handoff", rows_after_owner)
            self.assertIn("seg-old", rows_after_owner)
            self.assertNotIn("DIFFERENT OWNER SECRET", rows_after_owner)
            self.assertNotIn("seg-new", rows_after_owner)

            with_hud(app, _tree_hud_graph(run_id="r2", owner_session_id="seg-old"), received_at=30.0)
            rows_after_run = "\n".join(press(app, Key(CHAR, "r")))
            self.assertIn("Old owner r1 handoff", rows_after_run)
            self.assertIn("r1", rows_after_run)
            self.assertEqual(client.calls, [])


if __name__ == "__main__":
    unittest.main()
