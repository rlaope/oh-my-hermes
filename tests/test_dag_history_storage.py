"""Persisted DAG run history storage, pinned identity lookup, and bounds tests."""

from __future__ import annotations

import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from _delegation_state import PARENT, homes, start, stop  # noqa: E402
from omh.plugin_bundle.omh.dag_run import (  # noqa: E402
    DAG_SCHEMA_VERSION,
    record_path,
    write_run,
)
import omh.plugin_bundle.omh.delegation_graph as delegation_graph  # noqa: E402
from omh.plugin_bundle.omh.delegation_graph import (  # noqa: E402
    GRAPH_LINGER_SECONDS,
    LEDGER_PRUNED_STATUS,
    build_dag_history_graph,
    build_delegation_graph,
    list_dag_history,
)
from omh.plugin_bundle.omh.delegation_ledger import (  # noqa: E402
    LEDGER_MAX_AGE_SECONDS,
    ledger_path,
    read_ledger,
)
from omh.tui.dag_evidence import read_handoff, selected_node  # noqa: E402

NOW = 1_800_000_000.0
SEG_1 = PARENT
SEG_2 = "session-seg-2"
SEG_3 = "session-seg-3"
OTHER_CHAT = "session-other-chat"


def _write_dag_record(
    omh_home: Path,
    session_id: str,
    run_id: str,
    *,
    name: str = "Plan",
    updated_at: float = NOW,
    nodes: list[dict] | None = None,
    file_stem: str | None = None,
    record_session_id: str | None = None,
) -> Path:
    path = record_path(omh_home, session_id, file_stem or run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "schema_version": DAG_SCHEMA_VERSION,
        "run": run_id,
        "session_id": session_id if record_session_id is None else record_session_id,
        "name": name,
        "created_at": updated_at - 10.0,
        "updated_at": updated_at,
        "repairs": {},
        "nodes": nodes
        if nodes is not None
        else [
            {
                "id": "step-1",
                "label": "Step 1",
                "prompt": "Do step 1",
                "category": "quick",
                "depends_on": [],
                "write_scope": [],
                "attempts": [
                    {
                        "n": 1,
                        "handed_out_at": updated_at - 5.0,
                        "settled_at": updated_at,
                        "outcome": "accepted",
                        "token": "tok-1",
                    }
                ],
            }
        ],
    }
    write_run(path, record)
    return path


def _bind_ledger_child(
    omh_home: Path,
    ledger_session: str,
    child_session: str,
    run_id: str,
    node_id: str,
    *,
    attempt: int | None = 1,
    started_at: float = NOW - 4.0,
    stopped_at: float | None = NOW,
) -> None:
    lpath = ledger_path(omh_home, ledger_session)
    ledger = read_ledger(omh_home, ledger_session)
    assert ledger is not None
    for child in ledger.get("children", []):
        if child.get("session_id") == child_session:
            dag_meta: dict[str, object] = {"run": run_id, "node": node_id}
            if attempt is not None:
                dag_meta["attempt"] = attempt
            child["dag"] = dag_meta
            child["started_at"] = started_at
            if stopped_at is not None:
                child["stopped_at"] = stopped_at
    lpath.write_text(json.dumps(ledger), encoding="utf-8")


class DagHistoryStorageTests(unittest.TestCase):
    def test_fresh_empty_conversation_returns_empty_ok(self) -> None:
        with homes() as home:
            home.session(SEG_1, "claude-opus-5-5")
            listed = list_dag_history(home.omh, home.hermes, SEG_1, now=NOW + 10.0)
        self.assertEqual(listed["status"], "ok")
        self.assertEqual(listed["runs"], [])
        self.assertFalse(listed["runs_truncated"])
        self.assertTrue(listed["canonical_root"])

    def test_exact_lookup_across_compaction_segments_after_linger(self) -> None:
        with homes() as home:
            home.session(SEG_1, "claude-opus-5-5")
            _write_dag_record(home.omh, SEG_1, "run-old", name="Old Run", updated_at=NOW - 100.0)
            home.rotate(SEG_1, SEG_2, at=NOW)
            _write_dag_record(home.omh, SEG_2, "run-new", name="New Run", updated_at=NOW + 50.0)

            later = NOW + GRAPH_LINGER_SECONDS + 500.0
            listed = list_dag_history(home.omh, home.hermes, SEG_2, now=later)
            self.assertEqual(listed["status"], "ok")
            self.assertEqual([r["run"] for r in listed["runs"]], ["run-new", "run-old"])
            self.assertEqual([r["owner_session_id"] for r in listed["runs"]], [SEG_2, SEG_1])

            graph = build_dag_history_graph(
                home.omh,
                home.hermes,
                SEG_2,
                owner_session_id=SEG_1,
                run_id="run-old",
                expected_omh_home=listed["omh_home"],
                expected_root=listed["canonical_root"],
                now=later,
            )
        self.assertEqual(graph["status"], "active")
        self.assertEqual(graph["owner_session_id"], SEG_1)
        self.assertEqual(graph["dag_run"], "run-old")
        self.assertEqual(graph["dag_state"], "done")

    def test_duplicate_run_ids_across_segments_keep_distinct_entries_and_provenance(self) -> None:
        with homes() as home:
            home.session(SEG_1, "claude-opus-5-5")
            _write_dag_record(
                home.omh,
                SEG_1,
                "shared-run",
                name="Older Shared",
                updated_at=NOW + 10.0,
                nodes=[
                    {
                        "id": "step-1",
                        "label": "Older Step",
                        "prompt": "old",
                        "category": "quick",
                        "depends_on": [],
                        "write_scope": [],
                        "attempts": [{"n": 1, "handed_out_at": NOW + 5.0, "settled_at": NOW + 10.0, "outcome": "accepted"}],
                    }
                ],
            )
            start(home, "child-old", "sa-old", "Older Step", parent=SEG_1, now=NOW + 6.0)
            stop(home, "child-old", parent=SEG_1, now=NOW + 10.0)
            _bind_ledger_child(home.omh, SEG_1, "child-old", "shared-run", "step-1", attempt=1, started_at=NOW + 6.0)

            home.rotate(SEG_1, SEG_2, at=NOW + 20.0)
            _write_dag_record(
                home.omh,
                SEG_2,
                "shared-run",
                name="Newer Shared",
                updated_at=NOW + 30.0,
                nodes=[
                    {
                        "id": "step-1",
                        "label": "Newer Step",
                        "prompt": "new",
                        "category": "quick",
                        "depends_on": [],
                        "write_scope": [],
                        "attempts": [{"n": 1, "handed_out_at": NOW + 25.0}],
                    }
                ],
            )
            start(home, "child-new", "sa-new", "Newer Step", parent=SEG_2, now=NOW + 26.0)
            home.session("child-new", "claude-opus-5-5", parent=SEG_2, started=NOW + 26.0)
            home.usage("child-new", "claude-opus-5-5", last_seen=NOW + 30.0)
            _bind_ledger_child(
                home.omh, SEG_2, "child-new", "shared-run", "step-1", attempt=1, started_at=NOW + 26.0, stopped_at=None
            )

            listed = list_dag_history(home.omh, home.hermes, SEG_2, now=NOW + 40.0)
            self.assertEqual(listed["status"], "ok")
            self.assertEqual(
                [(r["owner_session_id"], r["run"], r["active"]) for r in listed["runs"]],
                [(SEG_2, "shared-run", True), (SEG_1, "shared-run", False)],
            )

            old_graph = build_dag_history_graph(
                home.omh, home.hermes, SEG_2, owner_session_id=SEG_1, run_id="shared-run", now=NOW + 40.0
            )
            new_graph = build_dag_history_graph(
                home.omh, home.hermes, SEG_2, owner_session_id=SEG_2, run_id="shared-run", now=NOW + 40.0
            )
        old_nodes = [n for n in old_graph["nodes"] if n.get("dag_node") == "step-1"]
        new_nodes = [n for n in new_graph["nodes"] if n.get("dag_node") == "step-1"]
        self.assertEqual(len(old_nodes), 1)
        self.assertEqual(len(new_nodes), 1)
        self.assertEqual(old_nodes[0]["title"], "Older Step")
        self.assertEqual(old_nodes[0]["state"], "done")
        self.assertEqual(new_nodes[0]["title"], "Newer Step")
        self.assertEqual(new_nodes[0]["state"], "dispatched")

    def test_cross_segment_child_requires_attempt_identity(self) -> None:
        with homes() as home:
            home.session(SEG_1, "claude-opus-5-5")
            _write_dag_record(
                home.omh,
                SEG_1,
                "run-cross",
                updated_at=NOW + 10.0,
                nodes=[
                    {
                        "id": "step-1",
                        "label": "Cross Step",
                        "prompt": "work",
                        "category": "quick",
                        "depends_on": [],
                        "write_scope": [],
                        "attempts": [{"n": 2, "handed_out_at": NOW + 10.0}],
                    }
                ],
            )
            home.rotate(SEG_1, SEG_2, at=NOW + 12.0)
            # Child in SEG_2 without attempt number must NOT bind cross-segment
            start(home, "child-no-att", "sa-1", "No Attempt", parent=SEG_2, now=NOW + 13.0)
            _bind_ledger_child(
                home.omh, SEG_2, "child-no-att", "run-cross", "step-1", attempt=None, started_at=NOW + 13.0, stopped_at=None
            )
            # Child in SEG_2 with wrong attempt number must NOT bind
            start(home, "child-wrong-att", "sa-2", "Wrong Attempt", parent=SEG_2, now=NOW + 14.0)
            _bind_ledger_child(
                home.omh, SEG_2, "child-wrong-att", "run-cross", "step-1", attempt=1, started_at=NOW + 14.0, stopped_at=None
            )

            graph = build_dag_history_graph(
                home.omh, home.hermes, SEG_2, owner_session_id=SEG_1, run_id="run-cross", now=NOW + 20.0
            )
        step = next(n for n in graph["nodes"] if n.get("dag_node") == "step-1")
        # Neither bogus child bound, so it's not running under child-no-att or child-wrong-att
        self.assertNotIn("child-no-att", str(step.get("session_tail") or ""))
        self.assertNotIn("child-wrong-att", str(step.get("session_tail") or ""))

    def test_different_conversation_is_rejected_and_not_listed(self) -> None:
        with homes() as home:
            home.session(SEG_1, "claude-opus-5-5")
            home.session(OTHER_CHAT, "claude-opus-5-5")
            _write_dag_record(home.omh, OTHER_CHAT, "other-run", name="Other Chat", updated_at=NOW)

            listed = list_dag_history(home.omh, home.hermes, SEG_1, now=NOW + 10.0)
            graph = build_dag_history_graph(
                home.omh, home.hermes, SEG_1, owner_session_id=OTHER_CHAT, run_id="other-run", now=NOW + 10.0
            )
        self.assertEqual(listed["status"], "ok")
        self.assertEqual(listed["runs"], [])
        self.assertEqual(graph["status"], "inactive")
        self.assertTrue(graph.get("missing"))
        self.assertEqual(graph.get("unavailable_reason"), "session_not_in_conversation")

    def test_deletion_and_exact_false_never_fall_back(self) -> None:
        with homes() as home:
            home.session(SEG_1, "claude-opus-5-5")
            p = _write_dag_record(home.omh, SEG_1, "run-del", updated_at=NOW)
            _write_dag_record(home.omh, SEG_1, "run-other", updated_at=NOW + 10.0)
            p.unlink()

            missing = build_dag_history_graph(
                home.omh, home.hermes, SEG_1, owner_session_id=SEG_1, run_id="run-del", now=NOW + 20.0
            )
            non_exact = build_dag_history_graph(
                home.omh, home.hermes, SEG_1, owner_session_id=SEG_1, run_id="run-other", exact=False, now=NOW + 20.0
            )
            invalid_id = build_dag_history_graph(
                home.omh, home.hermes, SEG_1, owner_session_id=SEG_1, run_id="../bad", now=NOW + 20.0
            )
        self.assertTrue(missing.get("missing"))
        self.assertEqual(missing.get("unavailable_reason"), "not_found")
        self.assertTrue(non_exact.get("missing"))
        self.assertEqual(non_exact.get("unavailable_reason"), "exact_required")
        self.assertTrue(invalid_id.get("missing"))
        self.assertEqual(invalid_id.get("unavailable_reason"), "invalid_identity")

    def test_inconsistent_filename_and_session_mismatch_rejected(self) -> None:
        with homes() as home:
            home.session(SEG_1, "claude-opus-5-5")
            _write_dag_record(
                home.omh, SEG_1, "real-id", file_stem="wrong-stem", updated_at=NOW
            )
            _write_dag_record(
                home.omh, SEG_1, "wrong-sess", record_session_id=OTHER_CHAT, updated_at=NOW
            )

            listed = list_dag_history(home.omh, home.hermes, SEG_1, now=NOW + 10.0)
            graph = build_dag_history_graph(
                home.omh, home.hermes, SEG_1, owner_session_id=SEG_1, run_id="wrong-sess", now=NOW + 10.0
            )
        self.assertEqual(listed["status"], "unavailable")
        self.assertEqual(listed["runs"], [])
        self.assertTrue(graph.get("unavailable"))
        self.assertEqual(graph.get("unavailable_reason"), "unreadable_record")

    def test_pruned_old_record_labels_unavailable_honestly(self) -> None:
        with homes() as home:
            home.session(SEG_1, "claude-opus-5-5")
            old_ts = NOW - LEDGER_MAX_AGE_SECONDS - 100.0
            _write_dag_record(
                home.omh,
                SEG_1,
                "run-pruned",
                updated_at=old_ts,
                nodes=[
                    {
                        "id": "step-open",
                        "label": "Open Step",
                        "prompt": "open",
                        "category": "quick",
                        "depends_on": [],
                        "write_scope": [],
                        "attempts": [{"n": 1, "handed_out_at": old_ts}],
                    },
                    {
                        "id": "step-pending",
                        "label": "Pending Step",
                        "prompt": "pending",
                        "category": "quick",
                        "depends_on": ["step-open"],
                        "write_scope": [],
                        "attempts": [],
                    },
                ],
            )
            listed = list_dag_history(home.omh, home.hermes, SEG_1, now=NOW)
            graph = build_dag_history_graph(
                home.omh, home.hermes, SEG_1, owner_session_id=SEG_1, run_id="run-pruned", now=NOW
            )
        self.assertEqual(listed["status"], "ok")
        entry = listed["runs"][0]
        self.assertTrue(entry["ledger_pruned"])
        self.assertEqual(entry["state"], "unavailable")
        self.assertFalse(entry["active"])
        self.assertTrue(graph["ledger_pruned"])
        self.assertEqual(graph["dag_state"], "unavailable")
        self.assertEqual(graph["child_telemetry_status"], LEDGER_PRUNED_STATUS)
        open_node = next(n for n in graph["nodes"] if n.get("dag_node") == "step-open")
        self.assertEqual(open_node["state"], "unknown")
        self.assertEqual(open_node["status"], LEDGER_PRUNED_STATUS)
        self.assertEqual(open_node["child_telemetry"], LEDGER_PRUNED_STATUS)

    def test_unattempted_old_record_not_falsely_pruned(self) -> None:
        with homes() as home:
            home.session(SEG_1, "claude-opus-5-5")
            old_ts = NOW - LEDGER_MAX_AGE_SECONDS - 100.0
            _write_dag_record(
                home.omh,
                SEG_1,
                "run-unattempted",
                updated_at=old_ts,
                nodes=[
                    {
                        "id": "step-1",
                        "label": "Not Started",
                        "prompt": "todo",
                        "category": "quick",
                        "depends_on": [],
                        "write_scope": [],
                        "attempts": [],
                    }
                ],
            )
            listed = list_dag_history(home.omh, home.hermes, SEG_1, now=NOW)
        self.assertFalse(listed["runs"][0]["ledger_pruned"])

    def test_db_and_symlink_store_unavailable(self) -> None:
        with homes() as home:
            home.session(SEG_1, "claude-opus-5-5")
            _write_dag_record(home.omh, SEG_1, "run-1", updated_at=NOW)
            db = home.hermes / "state.db"
            real_db = home.hermes / "real.db"
            db.rename(real_db)
            os.symlink(real_db, db)

            listed = list_dag_history(home.omh, home.hermes, SEG_1, now=NOW + 10.0)
            graph = build_dag_history_graph(
                home.omh, home.hermes, SEG_1, owner_session_id=SEG_1, run_id="run-1", now=NOW + 10.0
            )
        self.assertEqual(listed["status"], "unavailable")
        self.assertEqual(listed["error"], "unreadable:symlink")
        self.assertTrue(graph.get("unavailable"))
        self.assertEqual(graph.get("unavailable_reason"), "unreadable:symlink")

    def test_bounds_truncate_listing(self) -> None:
        with homes() as home:
            home.session(SEG_1, "claude-opus-5-5")
            for idx in range(5):
                _write_dag_record(home.omh, SEG_1, f"run-{idx}", updated_at=NOW + idx)

            listed = list_dag_history(home.omh, home.hermes, SEG_1, now=NOW + 10.0, limit=2, per_segment_limit=3)
            with patch.object(delegation_graph, "DAG_HISTORY_SCAN_LIMIT", 2):
                scan_capped = list_dag_history(home.omh, home.hermes, SEG_1, now=NOW + 10.0)
        self.assertEqual(listed["status"], "ok")
        self.assertEqual(len(listed["runs"]), 2)
        self.assertTrue(listed["runs_truncated"])
        self.assertTrue(scan_capped["runs_truncated"])
        self.assertLessEqual(len(scan_capped["runs"]), 2)

    def test_live_build_delegation_graph_unchanged_and_evidence_guards(self) -> None:
        with homes() as home:
            home.session(SEG_1, "claude-opus-5-5")
            _write_dag_record(home.omh, SEG_1, "run-live", updated_at=NOW)
            graph = build_delegation_graph(home.omh, home.hermes, SEG_1, now=NOW + 10.0)
            self.assertEqual(graph["status"], "active")
            self.assertEqual(graph["dag_run"], "run-live")
            self.assertEqual(graph["owner_session_id"], SEG_1)

            tuple_graph = {
                "scope": "session",
                "status": "settled",
                "dag_run": "run-live",
                "nodes": ({"id": "d:run-live:step-1", "dag_node": "step-1"},),
            }
            payload = {"delegation_graph": tuple_graph}
            self.assertIsNone(selected_node(payload, "d:run-live:step-1", allow_settled=False))
            self.assertIsNotNone(selected_node(payload, "d:run-live:step-1", allow_settled=True))
            self.assertIsNone(selected_node(payload, "d:other-run:step-1", allow_settled=True))
            # read_handoff rejects owner outside conversation
            self.assertEqual(
                read_handoff(home.omh, SEG_1, "d:run-live:step-1", owner_session_id=OTHER_CHAT, hermes_home=home.hermes),
                "",
            )


if __name__ == "__main__":
    unittest.main()
