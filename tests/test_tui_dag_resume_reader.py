"""Tests for bounded off-loop replay DAG resolver (`omh.tui.dag_resume_reader`)."""

from __future__ import annotations

import json
import threading
import time
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from _delegation_state import PARENT, homes  # noqa: E402
import omh.plugin_bundle.omh.delegation_graph as delegation_graph  # noqa: E402
from omh.plugin_bundle.omh.dag_run import DAG_SCHEMA_VERSION, record_path, write_run  # noqa: E402
from omh.tui.dag_history import DagHistoryContext  # noqa: E402
from omh.tui.dag_resume_reader import (  # noqa: E402
    DagResumeAnchor,
    DagResumeReader,
    extract_eligible_dag_anchors,
    extract_eligible_dag_call,
    resolve_dag_resume_anchors,
)

NOW = 1_800_000_000.0
SEG_1 = PARENT
SEG_2 = "session-seg-2"
OTHER_CHAT = "session-other-chat"


def _write_dag_record(
    omh_home,
    session_id: str,
    run_id: str,
    *,
    name: str = "Plan",
    updated_at: float = NOW,
) -> None:
    path = record_path(omh_home, session_id, run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "schema_version": DAG_SCHEMA_VERSION,
        "run": run_id,
        "session_id": session_id,
        "name": name,
        "created_at": updated_at - 10.0,
        "updated_at": updated_at,
        "repairs": {},
        "nodes": [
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
            },
            {
                "id": "step-2",
                "label": "Step 2",
                "prompt": "Do step 2",
                "category": "quick",
                "depends_on": ["step-1"],
                "write_scope": [],
                "attempts": [
                    {
                        "n": 1,
                        "handed_out_at": updated_at - 2.0,
                        "settled_at": updated_at,
                        "outcome": "accepted",
                        "token": "tok-2",
                    }
                ],
            },
        ],
    }
    write_run(path, record)


def _tool_msg(
    action: str,
    run_id: str,
    *,
    call_id: str = "c1",
    owner_session_id: str | None = None,
    extra_args: dict | None = None,
) -> dict:
    args: dict = {"action": action, "run": run_id}
    if owner_session_id is not None:
        args["owner_session_id"] = owner_session_id
    if extra_args:
        args.update(extra_args)
    return {
        "role": "tool",
        "name": "omh_dag",
        "tool_call_id": call_id,
        "context": f"{action} {run_id}",
        "args": args,
    }


def _wait_until(predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return False


class EligibilityTests(unittest.TestCase):
    def test_accepts_only_structured_run_changing_calls(self) -> None:
        for action in ("define", "repair", "extend", "settle", "cancel"):
            anchor = extract_eligible_dag_call(_tool_msg(action, f"run-{action}", call_id=f"id-{action}"))
            self.assertIsNotNone(anchor, action)
            assert anchor is not None
            self.assertEqual(anchor.action, action)
            self.assertEqual(anchor.run_id, f"run-{action}")

        for ignored_action in ("status", "ready", "export", "", "unknown"):
            self.assertIsNone(extract_eligible_dag_call(_tool_msg(ignored_action, "run-1")))

    def test_rejects_compacted_no_args_malformed_and_prose_rows(self) -> None:
        # Compacted legacy row: no `args` dict, only 80-col `context` and `content`
        self.assertIsNone(
            extract_eligible_dag_call(
                {
                    "role": "tool",
                    "name": "omh_dag",
                    "tool_call_id": "c-legacy",
                    "context": "define run=r-legacy",
                    "content": json.dumps({"action": "define", "dag_run": "r-legacy"}),
                }
            )
        )
        # Non-dict args
        self.assertIsNone(
            extract_eligible_dag_call(
                {"role": "tool", "name": "omh_dag", "tool_call_id": "c-str", "args": "define r1"}
            )
        )
        # Assistant markdown prose mentioning omh_dag
        self.assertIsNone(
            extract_eligible_dag_call(
                {"role": "assistant", "text": "omh_dag action=define run=r1", "args": {"action": "define", "run": "r1"}}
            )
        )
        # Other tool name
        self.assertIsNone(
            extract_eligible_dag_call(
                {"role": "tool", "name": "terminal", "args": {"action": "define", "run": "r1"}}
            )
        )
        # Invalid / path-traversal run IDs
        for bad_run in ("", "../escape", "bad run", 123, None):
            self.assertIsNone(
                extract_eligible_dag_call(
                    {"role": "tool", "name": "omh_dag", "args": {"action": "define", "run": bad_run}}
                )
            )
        # Malformed explicit owner
        self.assertIsNone(
            extract_eligible_dag_call(
                {"role": "tool", "name": "omh_dag", "args": {"action": "define", "run": "r1", "owner_session_id": 42}}
            )
        )

    def test_deduplicates_to_latest_and_bounds_tail_candidates(self) -> None:
        messages = [
            _tool_msg("define", "r1", call_id="c1"),
            _tool_msg("status", "r1", call_id="c2"),
            _tool_msg("settle", "r1", call_id="c3"),
            _tool_msg("define", "r2", call_id="c4"),
            _tool_msg("define", "r3", call_id="c5"),
            _tool_msg("extend", "r1", call_id="c6"),
        ]
        anchors, dropped = extract_eligible_dag_anchors(messages, max_candidates=2)
        self.assertEqual(dropped, 1)
        self.assertEqual([(a.run_id, a.anchor_id, a.action) for a in anchors], [
            ("r3", "c5", "define"),
            ("r1", "c6", "extend"),
        ])


class FileBackedResolutionTests(unittest.TestCase):
    def test_exact_and_rotated_unique_matches_resolve(self) -> None:
        with homes() as home:
            home.session(SEG_1, "claude-opus-5-5")
            _write_dag_record(home.omh, SEG_1, "run-old", name="Rotated Run", updated_at=NOW - 50.0)
            home.rotate(SEG_1, SEG_2, at=NOW)
            _write_dag_record(home.omh, SEG_2, "run-new", name="Current Run", updated_at=NOW + 10.0)

            ctx = DagHistoryContext(str(home.omh), str(home.hermes), SEG_2)
            anchors, dropped = extract_eligible_dag_anchors(
                [
                    _tool_msg("define", "run-old", call_id="c-old"),
                    _tool_msg("settle", "run-new", call_id="c-new"),
                ]
            )
            self.assertEqual(dropped, 0)
            snap = resolve_dag_resume_anchors(ctx, anchors)

        assert snap is not None
        self.assertEqual(snap.status, "ok")
        self.assertEqual([item.status for item in snap.items], ["ok", "ok"])
        self.assertEqual(snap.items[0].resolved_pin.owner_session_id, SEG_1)
        self.assertEqual(snap.items[0].resolved_pin.run_id, "run-old")
        self.assertEqual(snap.items[1].resolved_pin.owner_session_id, SEG_2)
        self.assertEqual(snap.items[1].resolved_pin.run_id, "run-new")
        self.assertTrue(
            any(
                edge.get("from") == "d:run-old:step-1" and edge.get("to") == "d:run-old:step-2"
                for edge in snap.items[0].graph["edges"]
            )
        )

    def test_missing_duplicate_cross_profile_and_incomplete_fail_closed(self) -> None:
        with homes() as home, homes() as other_home:
            home.session(SEG_1, "claude-opus-5-5")
            _write_dag_record(home.omh, SEG_1, "shared-run", name="Old Shared", updated_at=NOW)
            home.rotate(SEG_1, SEG_2, at=NOW + 10.0)
            _write_dag_record(home.omh, SEG_2, "shared-run", name="New Shared", updated_at=NOW + 20.0)
            _write_dag_record(home.omh, SEG_2, "unique-run", name="Unique", updated_at=NOW + 30.0)

            # Another profile/conversation with same run id must never match
            other_home.session(OTHER_CHAT, "claude-opus-5-5")
            _write_dag_record(other_home.omh, OTHER_CHAT, "other-profile-run", name="Foreign", updated_at=NOW)
            _write_dag_record(home.omh, OTHER_CHAT, "other-profile-run", name="Foreign Same OMH", updated_at=NOW)

            ctx = DagHistoryContext(str(home.omh), str(home.hermes), SEG_2)
            anchors = (
                DagResumeAnchor("a-dup", "a-dup", "define", "shared-run"),
                DagResumeAnchor("a-miss", "a-miss", "settle", "missing-run"),
                DagResumeAnchor("a-foreign", "a-foreign", "define", "other-profile-run"),
                DagResumeAnchor("a-ok", "a-ok", "define", "unique-run"),
            )
            snap = resolve_dag_resume_anchors(ctx, anchors)
            assert snap is not None
            self.assertEqual(
                [(i.anchor.anchor_id, i.status, i.reason) for i in snap.items],
                [
                    ("a-dup", "ambiguous", "duplicate_run_id"),
                    ("a-miss", "missing", "not_found"),
                    ("a-foreign", "missing", "not_found"),
                    ("a-ok", "ok", ""),
                ],
            )
            self.assertIsNone(snap.items[0].graph)
            self.assertIsNone(snap.items[1].graph)
            self.assertIsNone(snap.items[2].graph)
            self.assertIsNotNone(snap.items[3].graph)

            # Truncated listing -> indeterminate, never guesses uniqueness
            with patch.object(delegation_graph, "DAG_HISTORY_SCAN_LIMIT", 1):
                trunc_snap = resolve_dag_resume_anchors(
                    ctx, (DagResumeAnchor("a-ok", "a-ok", "define", "unique-run"),)
                )
            assert trunc_snap is not None
            self.assertEqual(trunc_snap.items[0].status, "indeterminate")
            self.assertEqual(trunc_snap.items[0].reason, "incomplete_lineage")
            self.assertIsNone(trunc_snap.items[0].graph)

            # Corrupt JSON record alongside valid run -> complete=False -> indeterminate
            corrupt = record_path(home.omh, SEG_1, "corrupt-run")
            corrupt.write_text("{not-json", encoding="utf-8")
            corrupt_snap = resolve_dag_resume_anchors(
                ctx, (DagResumeAnchor("a-ok", "a-ok", "define", "unique-run"),)
            )
            assert corrupt_snap is not None
            self.assertEqual(corrupt_snap.items[0].status, "indeterminate")
            self.assertEqual(corrupt_snap.items[0].reason, "incomplete_lineage")

    def test_explicit_owner_skips_listing_and_still_verifies_conversation(self) -> None:
        with homes() as home:
            home.session(SEG_1, "claude-opus-5-5")
            _write_dag_record(home.omh, SEG_1, "run-1", name="Explicit", updated_at=NOW)
            _write_dag_record(home.omh, OTHER_CHAT, "run-foreign", name="Foreign", updated_at=NOW)

            ctx = DagHistoryContext(str(home.omh), str(home.hermes), SEG_1)
            list_calls = 0

            def forbid_list(*_args, **_kwargs):
                nonlocal list_calls
                list_calls += 1
                raise AssertionError("list_runs should not be called when owner is explicit")

            snap = resolve_dag_resume_anchors(
                ctx,
                (
                    DagResumeAnchor("a-ok", "a-ok", "define", "run-1", owner_session_id=SEG_1),
                    DagResumeAnchor("a-bad", "a-bad", "define", "run-foreign", owner_session_id=OTHER_CHAT),
                ),
                list_runs=forbid_list,
            )
        assert snap is not None
        self.assertEqual(list_calls, 0)
        self.assertEqual(snap.items[0].status, "ok")
        self.assertEqual(snap.items[1].status, "missing")
        self.assertEqual(snap.items[1].reason, "session_not_in_conversation")


class AsyncReaderTests(unittest.TestCase):
    def test_nonblocking_coalesced_and_fenced_on_cancel_and_context_change(self) -> None:
        started_first = threading.Event()
        release_first = threading.Event()
        list_calls: list[str] = []
        build_calls: list[str] = []

        def fake_list(_omh, _hermes, session_id):
            list_calls.append(session_id)
            return {
                "status": "ok",
                "error": "",
                "omh_home": "/tmp/omh",
                "canonical_root": "/tmp/hermes",
                "session_id": session_id,
                "runs": [
                    {"omh_home": "/tmp/omh", "canonical_root": "/tmp/hermes", "owner_session_id": session_id, "run": "r1"},
                    {"omh_home": "/tmp/omh", "canonical_root": "/tmp/hermes", "owner_session_id": session_id, "run": "r2"},
                    {"omh_home": "/tmp/omh", "canonical_root": "/tmp/hermes", "owner_session_id": session_id, "run": "r3"},
                ],
                "runs_truncated": False,
                "complete": True,
            }

        def fake_build(_omh, _hermes, _session_id, *, owner_session_id, run_id, **_kw):
            build_calls.append(run_id)
            if run_id == "r1":
                started_first.set()
                release_first.wait(timeout=2.0)
            return {
                "scope": "session",
                "status": "settled",
                "dag_run": run_id,
                "owner_session_id": owner_session_id,
                "omh_home": "/tmp/omh",
                "canonical_root": "/tmp/hermes",
                "nodes": [],
                "edges": [],
            }

        ctx1 = DagHistoryContext("/tmp/omh", "/tmp/hermes", "sess-1")
        ctx2 = DagHistoryContext("/tmp/omh", "/tmp/hermes", "sess-2")
        reader = DagResumeReader(list_runs=fake_list, build_graph=fake_build, max_candidates=2)
        try:
            t0 = time.monotonic()
            reader.request(ctx1, (DagResumeAnchor("a1", "a1", "define", "r1"),))
            self.assertLess(time.monotonic() - t0, 0.2)
            self.assertTrue(started_first.wait(timeout=2.0))

            # Burst requests supersede r1 and coalesce r2 -> r3
            reader.request(ctx1, (DagResumeAnchor("a2", "a2", "define", "r2"),))
            gen3 = reader.request(ctx1, (DagResumeAnchor("a3", "a3", "define", "r3"),))
            release_first.set()

            taken: list = []
            self.assertTrue(
                _wait_until(lambda: (s := reader.take(expected_context=ctx1, min_generation=gen3)) is not None and not taken.append(s))
            )
            self.assertEqual(taken[0].items[0].anchor.run_id, "r3")
            self.assertNotIn("r2", build_calls)

            # Cancel drops any pending or in-flight result; context mismatch also drops
            woke = threading.Event()
            reader.request(ctx1, (DagResumeAnchor("a3", "a3", "define", "r3"),), wake=woke.set)
            self.assertTrue(woke.wait(timeout=2.0))
            self.assertIsNone(reader.take(expected_context=ctx2))

            reader.request(ctx1, (DagResumeAnchor("a3", "a3", "define", "r3"),))
            reader.cancel()
            time.sleep(0.03)
            self.assertIsNone(reader.take(expected_context=ctx1))
        finally:
            release_first.set()
            reader.close()

    def test_invalid_context_fails_closed(self) -> None:
        bad_ctx = DagHistoryContext("", "/tmp/hermes", "sess-1")
        snap = resolve_dag_resume_anchors(bad_ctx, (DagResumeAnchor("a1", "a1", "define", "r1"),))
        assert snap is not None
        self.assertEqual(snap.status, "unavailable")
        self.assertEqual(snap.error, "invalid_context")
        self.assertEqual(snap.items, ())

    def test_run_id_regex_matches_dag_run_and_request_after_close_is_noop(self) -> None:
        from omh.plugin_bundle.omh import dag_run
        from omh.tui import dag_resume_reader

        self.assertEqual(dag_resume_reader._DAG_ID_RE.pattern, dag_run._ID.pattern)
        reader = DagResumeReader()
        reader.close()
        ctx = DagHistoryContext("/tmp/omh", "/tmp/hermes", "sess-1")
        self.assertEqual(reader.request(ctx, (DagResumeAnchor("a1", "a1", "define", "r1"),)), 0)
        self.assertIsNone(reader._thread)


if __name__ == "__main__":
    unittest.main()
