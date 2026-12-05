"""App-level regression tests for inline saved DAG snapshot restoration on resume, /switch, and rebuild."""

from __future__ import annotations

import threading
import time
import unittest

from _local_package import load_local_package

load_local_package()

from _delegation_graphs import dag_export_run  # noqa: E402
from _delegation_state import PARENT, homes  # noqa: E402
from _tui_lines import lines_text  # noqa: E402
from omh.plugin_bundle.omh.dag_run import DAG_SCHEMA_VERSION, record_path  # noqa: E402
from omh.tui import dag_block  # noqa: E402
from omh.tui.dag_resume_reader import DagResumeReader  # noqa: E402
from omh.tui.keys import CHAR, Key  # noqa: E402
from omh.tui.pager import Pager  # noqa: E402
from omh.tui.style import TRUECOLOR  # noqa: E402
from omh.tui.theme import theme_named  # noqa: E402
from omh.tui.transcript import ToolGroup, Transcript, block_rows  # noqa: E402
from test_tui_delegation_block import screen  # noqa: E402
from test_tui_modes import make_app  # noqa: E402

NOW = 1_800_000_000.0


def _write_dag_record(
    omh_home,
    session_id: str,
    run_id: str,
    *,
    name: str = "Plan",
    updated_at: float = NOW,
    node_count: int = 2,
) -> None:
    path = record_path(omh_home, session_id, run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    nodes = []
    for idx in range(1, node_count + 1):
        nodes.append(
            {
                "id": f"step-{idx}",
                "label": f"Step {idx}",
                "prompt": f"Do step {idx}",
                "category": "quick",
                "depends_on": [f"step-{idx - 1}"] if idx > 1 and node_count <= 4 else [],
                "write_scope": [],
                "attempts": [
                    {
                        "n": 1,
                        "handed_out_at": updated_at - 5.0,
                        "settled_at": updated_at,
                        "outcome": "accepted",
                        "token": f"tok-{idx}",
                    }
                ],
            }
        )
    record = {
        "schema_version": DAG_SCHEMA_VERSION,
        "run": run_id,
        "session_id": session_id,
        "name": name,
        "created_at": updated_at - 10.0,
        "updated_at": updated_at,
        "repairs": {},
        "nodes": nodes,
    }
    import json

    path.write_text(json.dumps(record), encoding="utf-8")


def _dag_tool_msg(
    tool_call_id: str,
    action: str,
    run_id: str,
    *,
    owner_session_id: str | None = None,
) -> dict:
    args: dict[str, object] = {"action": action, "run": run_id}
    if owner_session_id is not None:
        args["owner_session_id"] = owner_session_id
    return {
        "role": "tool",
        "name": "omh_dag",
        "tool_call_id": tool_call_id,
        "args": args,
    }


def _wait_and_step(app, *, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app._take_dag_resume()
        if app.dag_resume_pending is None:
            return
        time.sleep(0.01)
    app._take_dag_resume()


class DagResumeAppTests(unittest.TestCase):
    def test_startup_resume_restores_two_runs_once_each_and_preserves_markdown_table(self) -> None:
        with homes() as home:
            home.session(PARENT, "claude-opus-5-5")
            _write_dag_record(home.omh, PARENT, "r-alpha", name="Alpha")
            _write_dag_record(home.omh, PARENT, "r-beta", name="Beta")
            app, client = make_app(
                rows=80,
                cols=110,
                environ={
                    "OMH_HOME": str(home.omh),
                    "HERMES_HOME": str(home.hermes),
                    "HERMES_TUI_RESUME": PARENT,
                },
            )
            try:
                messages = [
                    {"role": "user", "text": "Run two plans"},
                    _dag_tool_msg("tc-a1", "define", "r-alpha", owner_session_id=PARENT),
                    {"role": "assistant", "text": "Working on alpha."},
                    _dag_tool_msg("tc-a2", "settle", "r-alpha", owner_session_id=PARENT),
                    {"role": "tool", "name": "terminal", "tool_call_id": "tc-term", "args": {"command": "echo ok"}},
                    _dag_tool_msg("tc-b1", "define", "r-beta", owner_session_id=PARENT),
                    {
                        "role": "assistant",
                        "text": "Summary:\n\n| Col A | Col B |\n| --- | --- |\n| 1 | 2 |\n",
                    },
                ]
                def fake_call(method, params=None, **_kw):
                    if method == "session.resume":
                        return {
                            "session_id": "live-resumed-1",
                            "stored_session_id": PARENT,
                            "messages": messages,
                            "info": {"cwd": str(home.omh.parent)},
                        }
                    return {}

                client.call = fake_call  # type: ignore[method-assign]
                app.startup()
                _wait_and_step(app)

                dag_blocks = [b for b in app.transcript.blocks if isinstance(b, dag_block.DagBlock)]
                self.assertEqual(len(dag_blocks), 2)
                self.assertTrue(all(b.saved for b in dag_blocks))
                self.assertEqual([b.run_id for b in dag_blocks], ["r-alpha", "r-beta"])
                for blk in dag_blocks:
                    self.assertIn(dag_block.SAVED_PREFIX, blk.title)
                    self.assertNotIn("dag-ulw plan", blk.title)
                    self.assertNotIn("end ·", blk.title)

                # Alpha's snapshot must sit after tc-a2's ToolGroup (latest retained anchor), not tc-a1's.
                alpha_idx = app.transcript.blocks.index(dag_blocks[0])
                prev_block = app.transcript.blocks[alpha_idx - 1]
                self.assertIsInstance(prev_block, ToolGroup)
                self.assertIn("tc-a2", [r.tool_id for r in prev_block.tools])

                rendered = "\n".join(screen(app))
                self.assertIn(dag_block.SAVED_PREFIX, rendered)
                self.assertIn("r-alpha", rendered)
                self.assertIn("r-beta", rendered)
                self.assertIn("Col A", rendered)
                self.assertIn("Col B", rendered)
            finally:
                if app.dag_resume_reader is not None:
                    app.dag_resume_reader.close()

    def test_switch_restores_target_session_and_drops_stale_worker_result(self) -> None:
        with homes() as home:
            sess_a = PARENT
            sess_b = "sess-b"
            home.session(sess_a, "claude-opus-5-5")
            home.session(sess_b, "claude-opus-5-5")
            _write_dag_record(home.omh, sess_a, "r-a", name="Run A")
            _write_dag_record(home.omh, sess_b, "r-b", name="Run B")

            gate_a = threading.Event()
            started_a = threading.Event()

            def gated_build(omh_home, hermes_home, session_id, **kwargs):
                if kwargs.get("run_id") == "r-a":
                    started_a.set()
                    gate_a.wait(timeout=2.0)
                from omh.tui.dag_history import _default_build_graph

                return _default_build_graph(omh_home, hermes_home, session_id, **kwargs)

            app, _client = make_app(
                rows=40,
                cols=110,
                environ={"OMH_HOME": str(home.omh), "HERMES_HOME": str(home.hermes)},
            )
            app.make_dag_resume_reader = lambda *, clock=time.time: DagResumeReader(
                clock=clock, build_graph=gated_build
            )
            try:
                # Enter session A with slow/gated read.
                app._on_session_resumed(
                    sess_a,
                    {
                        "session_id": "live-a",
                        "stored_session_id": sess_a,
                        "messages": [
                            {"role": "user", "text": "Session A"},
                            _dag_tool_msg("tc-a", "define", "r-a", owner_session_id=sess_a),
                        ],
                        "info": {"cwd": str(home.omh.parent)},
                    },
                )
                self.assertTrue(started_a.wait(timeout=2.0))

                # Switch to session B while A's read is blocked.
                app._on_session_resumed(
                    sess_b,
                    {
                        "session_id": "live-b",
                        "stored_session_id": sess_b,
                        "messages": [
                            {"role": "user", "text": "Session B"},
                            _dag_tool_msg("tc-b", "define", "r-b", owner_session_id=sess_b),
                        ],
                        "info": {"cwd": str(home.omh.parent)},
                    },
                )
                gate_a.set()
                _wait_and_step(app)

                dag_blocks = [b for b in app.transcript.blocks if isinstance(b, dag_block.DagBlock)]
                self.assertEqual([b.run_id for b in dag_blocks], ["r-b"])
                self.assertEqual(dag_blocks[0].owner_session_id, sess_b)
            finally:
                gate_a.set()
                if app.dag_resume_reader is not None:
                    app.dag_resume_reader.close()

    def test_rewind_drops_pre_cut_read_and_cut_anchors(self) -> None:
        with homes() as home:
            home.session(PARENT, "claude-opus-5-5")
            _write_dag_record(home.omh, PARENT, "r-kept", name="Kept")
            _write_dag_record(home.omh, PARENT, "r-cut", name="Cut")

            gate = threading.Event()
            started = threading.Event()

            def gated_build(omh_home, hermes_home, session_id, **kwargs):
                if kwargs.get("run_id") == "r-cut":
                    started.set()
                    gate.wait(timeout=2.0)
                from omh.tui.dag_history import _default_build_graph

                return _default_build_graph(omh_home, hermes_home, session_id, **kwargs)

            app, _client = make_app(
                rows=40,
                cols=110,
                environ={"OMH_HOME": str(home.omh), "HERMES_HOME": str(home.hermes)},
            )
            app.make_dag_resume_reader = lambda *, clock=time.time: DagResumeReader(
                clock=clock, build_graph=gated_build
            )
            try:
                app._on_session_resumed(
                    PARENT,
                    {
                        "session_id": "live-resumed-1",
                        "stored_session_id": PARENT,
                        "messages": [
                            {"role": "user", "text": "Turn 1"},
                            _dag_tool_msg("tc-1", "define", "r-kept", owner_session_id=PARENT),
                            {"role": "user", "text": "Turn 2"},
                            _dag_tool_msg("tc-2", "define", "r-cut", owner_session_id=PARENT),
                        ],
                        "info": {"cwd": str(home.omh.parent)},
                    },
                )
                self.assertTrue(started.wait(timeout=2.0))

                # Rewind drops Turn 2 and r-cut.
                app._restart_transcript(
                    [
                        {"role": "user", "text": "Turn 1"},
                        _dag_tool_msg("tc-1", "define", "r-kept", owner_session_id=PARENT),
                    ]
                )
                gate.set()
                _wait_and_step(app)

                dag_blocks = [b for b in app.transcript.blocks if isinstance(b, dag_block.DagBlock)]
                self.assertEqual([b.run_id for b in dag_blocks], ["r-kept"])
            finally:
                gate.set()
                if app.dag_resume_reader is not None:
                    app.dag_resume_reader.close()

    def test_authority_epoch_change_drops_stale_snapshot(self) -> None:
        with homes() as home:
            home.session(PARENT, "claude-opus-5-5")
            _write_dag_record(home.omh, PARENT, "r-epoch", name="Epoch")
            app, _client = make_app(
                rows=40,
                cols=110,
                environ={"OMH_HOME": str(home.omh), "HERMES_HOME": str(home.hermes)},
            )
            try:
                app._on_session_resumed(
                    PARENT,
                    {
                        "session_id": "live-resumed-1",
                        "stored_session_id": PARENT,
                        "authority_epoch": 1,
                        "messages": [
                            {"role": "user", "text": "Turn 1"},
                            _dag_tool_msg("tc-1", "define", "r-epoch", owner_session_id=PARENT),
                        ],
                        "info": {"cwd": str(home.omh.parent)},
                    },
                )
                app.authority_epoch = 2
                _wait_and_step(app)
                self.assertFalse(any(isinstance(b, dag_block.DagBlock) for b in app.transcript.blocks))
            finally:
                if app.dag_resume_reader is not None:
                    app.dag_resume_reader.close()

    def test_pager_and_live_turn_defer_and_dedupe_against_live_block(self) -> None:
        with homes() as home:
            home.session(PARENT, "claude-opus-5-5")
            _write_dag_record(home.omh, PARENT, "r-live", name="LiveRun")
            app, _client = make_app(
                rows=40,
                cols=110,
                environ={"OMH_HOME": str(home.omh), "HERMES_HOME": str(home.hermes)},
            )
            try:
                app._on_session_resumed(
                    PARENT,
                    {
                        "session_id": "live-resumed-1",
                        "stored_session_id": PARENT,
                        "messages": [
                            {"role": "user", "text": "Turn 1"},
                            _dag_tool_msg("tc-1", "define", "r-live", owner_session_id=PARENT),
                        ],
                        "info": {"cwd": str(home.omh.parent)},
                    },
                )
                # Hold behind pager first.
                app.pager = Pager("help", ["line"])
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    app._take_dag_resume()
                    if app.dag_resume_pending is not None and app.dag_resume_pending.deferred is not None:
                        break
                    time.sleep(0.01)
                pending = app.dag_resume_pending
                assert pending is not None
                self.assertIsNotNone(pending.deferred)
                self.assertFalse(any(isinstance(b, dag_block.DagBlock) for b in app.transcript.blocks))

                # Close pager while a live turn is busy and prints a live DagBlock for the same run.
                app.pager = None
                app.turn_pending = True
                live_graph = dag_export_run()
                live_graph["dag_run"] = "r-live"
                live_graph["owner_session_id"] = PARENT
                app.transcript.add_aside(dag_block.DagBlock("plan", live_graph))
                app._take_dag_resume()
                # Still deferred because turn_pending is True.
                self.assertIsNotNone(app.dag_resume_pending)

                # Turn ends -> pending saved block is deduped against live block.
                app.turn_pending = False
                app._take_dag_resume()
                self.assertIsNone(app.dag_resume_pending)
                dag_blocks = [b for b in app.transcript.blocks if isinstance(b, dag_block.DagBlock)]
                self.assertEqual(len(dag_blocks), 1)
                self.assertFalse(dag_blocks[0].saved)
            finally:
                if app.dag_resume_reader is not None:
                    app.dag_resume_reader.close()

    def test_blocked_read_does_not_block_typing_and_subagent_view_skips(self) -> None:
        with homes() as home:
            home.session(PARENT, "claude-opus-5-5")
            _write_dag_record(home.omh, PARENT, "r-slow", name="Slow")
            gate = threading.Event()
            started = threading.Event()

            def slow_build(omh_home, hermes_home, session_id, **kwargs):
                started.set()
                gate.wait(timeout=2.0)
                from omh.tui.dag_history import _default_build_graph

                return _default_build_graph(omh_home, hermes_home, session_id, **kwargs)

            app, _client = make_app(
                rows=40,
                cols=110,
                environ={"OMH_HOME": str(home.omh), "HERMES_HOME": str(home.hermes)},
            )
            app.make_dag_resume_reader = lambda *, clock=time.time: DagResumeReader(
                clock=clock, build_graph=slow_build
            )
            try:
                app._on_session_resumed(
                    PARENT,
                    {
                        "session_id": "live-resumed-1",
                        "stored_session_id": PARENT,
                        "messages": [
                            {"role": "user", "text": "Turn 1"},
                            _dag_tool_msg("tc-1", "define", "r-slow", owner_session_id=PARENT),
                        ],
                        "info": {"cwd": str(home.omh.parent)},
                    },
                )
                self.assertTrue(started.wait(timeout=2.0))
                t0 = time.monotonic()
                app._on_input(Key(CHAR, "h"))
                app._on_input(Key(CHAR, "i"))
                self.assertLess(time.monotonic() - t0, 0.2)
                self.assertEqual(app._draft().text, "hi")

                # Subagent transcript replay must not schedule or insert DagBlocks.
                sub = Transcript(time.monotonic)
                app._draw_history(
                    [{"role": "user", "text": "Sub"}, _dag_tool_msg("tc-sub", "define", "r-slow")],
                    into=sub,
                )
                self.assertFalse(any(isinstance(b, dag_block.DagBlock) for b in sub.blocks))
            finally:
                gate.set()
                if app.dag_resume_reader is not None:
                    app.dag_resume_reader.close()

    def test_large_saved_graph_condenses_with_saved_label(self) -> None:
        graph = dag_export_run()
        graph["dag_run"] = "r-big"
        graph["status"] = "settled"
        graph["hidden_nodes"] = 20
        graph["hidden_by_group"] = {"layer 1": 20}
        graph["group_order"] = ["layer 1"]
        block = dag_block.DagBlock(
            dag_block.saved_title(graph, run_id="r-big"),
            graph,
            saved=True,
            run_id="r-big",
        )
        rows = lines_text(block_rows(block, 100, theme_named("spectrum", TRUECOLOR)))
        joined = "\n".join(rows)
        self.assertIn(dag_block.SAVED_PREFIX, joined)
        self.assertIn(dag_block.MORE_NOTE, joined)
        self.assertNotIn("dag-ulw", joined)

    def test_subagent_view_defers_rather_than_discards_saved_dag_resume(self) -> None:
        with homes() as home:
            home.session(PARENT, "claude-opus-5-5")
            _write_dag_record(home.omh, PARENT, "r-view", name="Deferred View")

            app, _client = make_app(
                rows=40,
                cols=110,
                environ={"OMH_HOME": str(home.omh), "HERMES_HOME": str(home.hermes)},
            )
            try:
                app._on_session_resumed(
                    PARENT,
                    {
                        "session_id": "live-view-1",
                        "stored_session_id": PARENT,
                        "messages": [
                            {"role": "user", "text": "Turn 1"},
                            _dag_tool_msg("tc-1", "define", "r-view", owner_session_id=PARENT),
                        ],
                        "info": {"cwd": str(home.omh.parent)},
                    },
                )
                assert app.dag_resume_reader is not None
                app.viewing = object()
                deadline = time.monotonic() + 2.0
                while time.monotonic() < deadline:
                    app._take_dag_resume()
                    if app.dag_resume_pending is not None and app.dag_resume_pending.deferred is not None:
                        break
                    time.sleep(0.01)
                self.assertIsNotNone(app.dag_resume_pending)
                self.assertIsNotNone(app.dag_resume_pending.deferred)
                self.assertFalse(any(isinstance(b, dag_block.DagBlock) for b in app.transcript.blocks))

                app.viewing = None
                app._take_dag_resume()
                dag_blocks = [b for b in app.transcript.blocks if isinstance(b, dag_block.DagBlock)]
                self.assertEqual([b.run_id for b in dag_blocks], ["r-view"])
            finally:
                if app.dag_resume_reader is not None:
                    app.dag_resume_reader.close()

    def test_insert_saved_dag_blocks_ignores_empty_anchor_and_advances_cursor(self) -> None:
        transcript = Transcript(time.monotonic)
        transcript.add_recorded_tools([{"role": "tool", "name": "omh_dag", "tool_call_id": ""}])
        transcript.add_recorded_tools([{"role": "tool", "name": "omh_dag", "tool_call_id": "tc-1"}])
        transcript.add_assistant("Done")
        transcript._cursor = 2
        graph = dag_export_run()
        empty_block = dag_block.DagBlock(
            dag_block.saved_title(graph, run_id="r-empty"), graph, saved=True, run_id="r-empty"
        )
        valid_block = dag_block.DagBlock(
            dag_block.saved_title(graph, run_id="r-ok"), graph, saved=True, run_id="r-ok"
        )
        inserted = transcript.insert_saved_dag_blocks([("", empty_block), ("tc-1", valid_block)])
        self.assertEqual(inserted, 1)
        self.assertEqual([b.run_id for b in transcript.blocks if isinstance(b, dag_block.DagBlock)], ["r-ok"])
        self.assertEqual(transcript._cursor, 3)


if __name__ == "__main__":
    unittest.main()
