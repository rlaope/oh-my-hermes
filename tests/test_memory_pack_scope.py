"""`omh memory pack` scopes reviewed records the way the recall pack does.

The reviewed-records snapshot is labelled project/default while each item
carries the scope its record was captured under. Before this, the scope
filter matched labels only, so `--scope-kind thread --scope-ref <session>`
and `--scope-kind project --scope-ref <identity>` both came back empty, and
the default project pack carried every session's thread records.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from project_identity_fixture import PROJECT_IDENTITY, memory_paths as resolve_paths

from omh.workflows import memory
from omh.workflows.memory import build_handoff_context_pack

# Captured ten days before the real clock: the pack builder judges records against the real time, and a fixed
# date ages past the 90-day review cadence (it did on 2026-11-30, failing every pack test).
CAPTURED_AT = (datetime.now(timezone.utc) - timedelta(days=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
SESSION = "session-a"
OTHER_SESSION = "session-b"


def approve(root: Path, summary: str, **capture: Any) -> dict[str, Any]:
    paths = resolve_paths(root / ".omh", root / ".hermes")
    # The review cadence is explicit: capture runs at the frozen CAPTURED_AT, but the read path checks staleness
    # against the real clock, so the default 90-day deadline from that date would drop every record from the
    # pack once the real date passes it. The longest cadence a record can carry keeps these records current.
    # A test about the default cadence passes stale_after_days=None.
    capture.setdefault("stale_after_days", memory.MAX_RETENTION_DAYS)
    with patch.object(memory, "utc_now", return_value=CAPTURED_AT):
        candidate = memory.capture_project_memory_candidate(paths, summary, **capture)["candidate"]
        assert isinstance(candidate, dict)
        record = memory.approve_project_memory_candidate(paths, candidate["candidate_id"], approved_by="user")["record"]
        assert isinstance(record, dict)
        return record


def _memory_items(pack: dict[str, Any], key: str) -> list[dict[str, Any]]:
    return [item for item in pack[key] if isinstance(item, dict) and item.get("source") == "omh_memory"]


class HandoffPackScopeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.paths = resolve_paths(self.root / ".omh", self.root / ".hermes")
        self.project = approve(self.root, "the project deploys from the main branch")
        self.own_thread = approve(self.root, "this session prefers the staging bucket", scope_kind="thread", scope_ref=SESSION)
        self.other_thread = approve(self.root, "another session prefers the canary bucket", scope_kind="thread", scope_ref=OTHER_SESSION)

    def included_ids(self, pack: dict[str, Any]) -> set[str]:
        return {str(item["item_id"]) for item in _memory_items(pack, "included_context")}

    def excluded_reasons(self, pack: dict[str, Any]) -> dict[str, str]:
        return {str(item["item_id"]): str(item["reason"]) for item in _memory_items(pack, "excluded_context")}

    def test_a_thread_pack_holds_that_sessions_records_only(self) -> None:
        pack = build_handoff_context_pack(self.paths, scope_kind="thread", scope_ref=SESSION)
        self.assertEqual(pack["scope"], {"kind": "thread", "ref": SESSION})
        self.assertEqual(self.included_ids(pack), {self.own_thread["record_id"]})
        self.assertNotIn(self.project["summary"], str(pack))
        self.assertNotIn(self.other_thread["summary"], str(pack))

    def test_a_project_pack_by_identity_holds_the_project_records(self) -> None:
        pack = build_handoff_context_pack(self.paths, scope_kind="project", scope_ref=PROJECT_IDENTITY)
        self.assertEqual(self.included_ids(pack), {self.project["record_id"]})
        self.assertNotIn(self.own_thread["summary"], str(pack))

    def test_the_default_pack_carries_only_its_own_sessions_thread_records(self) -> None:
        pack = build_handoff_context_pack(self.paths, session_id=SESSION)
        self.assertEqual(pack["scope"], {"kind": "project", "ref": PROJECT_IDENTITY})
        self.assertEqual(self.included_ids(pack), {self.project["record_id"], self.own_thread["record_id"]})
        # Listed, not dropped: this surface enumerates its exclusions.
        self.assertEqual(self.excluded_reasons(pack), {self.other_thread["record_id"]: "scope_mismatch"})

    def test_a_pack_without_a_session_carries_no_thread_records(self) -> None:
        pack = build_handoff_context_pack(self.paths)
        self.assertEqual(self.included_ids(pack), {self.project["record_id"]})
        self.assertEqual(
            self.excluded_reasons(pack),
            {self.own_thread["record_id"]: "scope_mismatch", self.other_thread["record_id"]: "scope_mismatch"},
        )

    def test_an_explicit_pack_for_the_resolved_identity_is_the_default_pack(self) -> None:
        # The setup, runtime-state and catalog-hint snapshots are labelled
        # project/default; the wrapper-session snapshot carries a thread scope
        # and conflicts with the setup profile's executor. A pack asked for the
        # resolved identity by name must carry all of them, so it reaches the
        # same included items and the same exclusions -- conflicts included.
        session_dir = self.paths.runtime_wrapper_sessions_dir / "sess1"
        session_dir.mkdir(parents=True)
        (session_dir / "session.json").write_text(
            json.dumps({"status": "running", "selected_executor_profile": "codex"}), encoding="utf-8"
        )
        default = build_handoff_context_pack(self.paths)
        explicit = build_handoff_context_pack(self.paths, scope_kind="project", scope_ref=PROJECT_IDENTITY)
        self.assertEqual(explicit["scope"], default["scope"])
        self.assertEqual(
            [(item["source"], item["item_id"]) for item in explicit["included_context"]],
            [(item["source"], item["item_id"]) for item in default["included_context"]],
        )
        self.assertEqual(
            [(item["item_id"], item["reason"]) for item in explicit["excluded_context"]],
            [(item["item_id"], item["reason"]) for item in default["excluded_context"]],
        )
        sources = {item["source"] for item in explicit["included_context"]}
        self.assertLessEqual({"catalog_hint", "wrapper_session"}, sources)
        self.assertIn("blocked_by_unresolved_conflict", {item["reason"] for item in explicit["excluded_context"]})

    def test_a_pack_for_another_identity_borrows_no_default_labelled_snapshot(self) -> None:
        pack = build_handoff_context_pack(self.paths, scope_kind="project", scope_ref="prj:" + "b" * 64)
        self.assertEqual(pack["included_context"], [])
        self.assertEqual(pack["excluded_context"], [])

    def test_another_projects_record_is_listed_not_skipped(self) -> None:
        foreign = approve(self.root, "the other project deploys from release branches", scope_kind="project", scope_ref="elsewhere")
        pack = build_handoff_context_pack(self.paths, session_id=SESSION)
        self.assertNotIn(foreign["record_id"], self.included_ids(pack))
        self.assertEqual(self.excluded_reasons(pack)[foreign["record_id"]], "scope_mismatch")

    def test_a_label_only_snapshot_still_matches_on_its_label(self) -> None:
        # Snapshots whose items carry no scope of their own (setup, runtime
        # state) keep matching by label, so a project/default pack is unchanged.
        snapshots = [
            {"source": "setup", "scope": {"kind": "project", "ref": "default"}, "items": [{"item_id": "s1", "key": "k", "summary": "x"}]},
            {"source": "setup", "scope": {"kind": "target", "ref": "codex"}, "items": [{"item_id": "s2", "key": "k", "summary": "y"}]},
        ]
        kept = memory._filter_snapshots_by_scope(snapshots, scope_kind="project", scope_ref="default")
        self.assertEqual([snapshot["items"][0]["item_id"] for snapshot in kept], ["s1"])
        self.assertEqual(memory._filter_snapshots_by_scope(snapshots, scope_kind="thread", scope_ref=SESSION), [])


if __name__ == "__main__":
    unittest.main()
