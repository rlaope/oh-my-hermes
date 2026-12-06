"""Tests for zero-CLI live automatic bitemporal entity graph, 1-hop recall expansion,
quiet background dreaming/reflect on session end, and natural-language guidance.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _local_package import load_local_package

load_local_package()

from omh.catalogs.roles import role_definitions, role_file_markdown  # noqa: E402
from omh.plugin_bundle.omh.memory_dreaming import (  # noqa: E402
    DEFAULT_TURN_INTERVAL,
    DREAMING_HANDOFF_SCHEMA_VERSION,
    consolidation_path,
)
from omh.plugin_bundle.omh.memory_governance import (  # noqa: E402
    PRINCIPAL_PROJECT_MEMORY_RECORD_SCHEMA_VERSION,
    canonical_payload_digest,
    stable_artifact_identity,
)
from omh.plugin_bundle.omh.memory_graph import (  # noqa: E402
    graph_db_path,
    index_record_into_graph,
    query_entity_neighbors,
    sync_records_to_graph,
    upsert_entity_edge,
)
from omh.plugin_bundle.omh.memory_provider import OmhMemoryProvider  # noqa: E402
from omh.plugin_bundle.omh.memory_recall_selector import select_memory_recall  # noqa: E402
from omh.plugin_bundle.omh.memory_records import read_record_store_snapshot  # noqa: E402
from omh.plugin_bundle.omh.project_identity import resolve_project_identity  # noqa: E402
from omh.plugin_bundle.omh.tools.memory_tool import omh_memory_handler, omh_remember_handler  # noqa: E402
from omh.workflows.memory_retrieval_fixtures import _record, materialize_fixture_record  # noqa: E402


def _init_git_repo(repo_dir: Path) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_dir, check=True)
    subprocess.run(["git", "remote", "add", "origin", "https://example.com/org/demo-live-graph.git"], cwd=repo_dir, check=True)
    identity = resolve_project_identity(repo_dir).identity
    assert identity, "expected resolved git project identity"
    return identity


def _write_fixture_records(omh_home: Path, specs: list[dict[str, object]]) -> list[dict[str, object]]:
    records_dir = omh_home / "memory" / "records"
    reviews_dir = omh_home / "memory" / "reviews"
    records_dir.mkdir(parents=True, exist_ok=True)
    reviews_dir.mkdir(parents=True, exist_ok=True)
    written: list[dict[str, object]] = []
    for spec in specs:
        record, review = materialize_fixture_record(spec)
        (records_dir / f"{record['record_id']}.json").write_text(
            json.dumps(record, sort_keys=True), encoding="utf-8"
        )
        (reviews_dir / f"{review['review_id']}.json").write_text(
            json.dumps(review, sort_keys=True), encoding="utf-8"
        )
        written.append(record)
    return written


def _write_v3_principal_record(
    omh_home: Path,
    *,
    record_id: str,
    summary: str,
    scope_kind: str = "user-global",
    scope_ref: str = "default",
    principal_ref: str = "principal:v1:alice",
) -> dict[str, object]:
    records_dir = omh_home / "memory" / "records"
    reviews_dir = omh_home / "memory" / "reviews"
    records_dir.mkdir(parents=True, exist_ok=True)
    reviews_dir.mkdir(parents=True, exist_ok=True)
    rec, rev = materialize_fixture_record(
        _record(
            record_id,
            summary,
            approved_at="2026-05-03T10:00:00Z",
            scope_kind=scope_kind,
            scope_ref=scope_ref,
        )
    )
    rec["schema_version"] = PRINCIPAL_PROJECT_MEMORY_RECORD_SCHEMA_VERSION
    rec["identity"] = {
        "schema_version": "omh_memory_identity/v1",
        "subject_principal": principal_ref,
        "event_actor": {"principal": principal_ref, "actor_kind": "human"},
        "reviewer": {"principal": principal_ref, "review_ref": "rev_test"},
        "executor_perspective": "hermes",
        "audience": {
            "schema_version": "omh_memory_audience/v1",
            "kind": "subject_only",
            "principal_refs": [principal_ref],
            "review_ref": "rev_test",
        },
    }
    rec["admission"]["payload_digest"] = canonical_payload_digest(rec)
    rev["artifact_identity"] = stable_artifact_identity(rec)
    (records_dir / f"{record_id}.json").write_text(json.dumps(rec, sort_keys=True), encoding="utf-8")
    (reviews_dir / f"{rev['review_id']}.json").write_text(json.dumps(rev, sort_keys=True), encoding="utf-8")
    return rec


class LiveGraphSyncAndRecallTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory(prefix="omh-live-graph-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.omh_home = self.root / ".omh"
        self.hermes_home = self.root / ".hermes"
        self.workspace = self.root / "repo"
        self.project_identity = _init_git_repo(self.workspace)
        self.omh_home.mkdir(parents=True, exist_ok=True)
        self.hermes_home.mkdir(parents=True, exist_ok=True)

    def _start_provider(self, session_id: str, **kwargs: object) -> OmhMemoryProvider:
        provider = OmhMemoryProvider(self.omh_home, hermes_home=self.hermes_home)
        provider.initialize(
            session_id,
            hermes_home=str(self.hermes_home),
            platform="cli",
            agent_context="primary",
            cwd=str(self.workspace),
            **kwargs,
        )
        return provider

    def _capture(self, session_id: str, summary: str, **extra: object) -> dict[str, object]:
        with patch.dict(os.environ, {"OMH_HOME": str(self.omh_home), "HERMES_HOME": str(self.hermes_home)}):
            raw = omh_memory_handler(
                {"action": "capture", "summary": summary, "scope": "project", **extra},
                session_id=session_id,
                cwd=str(self.workspace),
            )
        return json.loads(raw)

    def _remember_save(self, session_id: str, summary: str, **extra: object) -> dict[str, object]:
        with patch.dict(os.environ, {"OMH_HOME": str(self.omh_home), "HERMES_HOME": str(self.hermes_home)}):
            raw = omh_remember_handler(
                {"action": "save", "summary": summary, **extra},
                session_id=session_id,
                cwd=str(self.workspace),
            )
        return json.loads(raw)

    def test_capture_and_remember_automatically_populate_graph_and_enable_1hop_live_recall(self) -> None:
        self._start_provider("sess-capture")

        cap1 = self._capture("sess-capture", "checkout-api depends on redis-primary for locks.")
        self.assertEqual(cap1["status"], "remembered", cap1)
        rec1_id = str(cap1["record_id"])

        cap2 = self._remember_save("sess-capture", "redis-primary is deployed to seoul-az1.")
        self.assertEqual(cap2["status"], "remembered", cap2)
        rec2_id = str(cap2["record_id"])

        # Zero CLI commands were run, yet graph.sqlite is already populated for the record scope.
        mem_dir = self.omh_home / "memory"
        db_path = graph_db_path(mem_dir)
        self.assertTrue(db_path.is_file())

        scope_key = f"project:{self.project_identity}"
        neighbors = query_entity_neighbors(mem_dir, "checkout-api", [scope_key], active_only=True, no_disk_writes=True)
        self.assertIn(rec1_id, neighbors["direct_record_ids"])
        self.assertIn(rec2_id, neighbors["expanded_record_ids"])

        # Fresh session: live prefetch for "checkout-api" recalls BOTH rec1 (direct) AND rec2 (1-hop, zero lexical overlap).
        reader = self._start_provider("sess-recall")
        reader.on_turn_start(1, "checkout-api")
        pack = reader.prefetch("checkout-api")
        self.assertIn("checkout-api depends on redis-primary for locks.", pack)
        self.assertIn("redis-primary is deployed to seoul-az1.", pack)
        self.assertLess(
            pack.index("checkout-api depends on redis-primary for locks."),
            pack.index("redis-primary is deployed to seoul-az1."),
        )

        # Tool recall (omh_memory & omh_remember) also automatically expands 1-hop connected records.
        with patch.dict(os.environ, {"OMH_HOME": str(self.omh_home), "HERMES_HOME": str(self.hermes_home)}):
            tool_res = json.loads(
                omh_memory_handler({"action": "recall", "query": "checkout-api"}, session_id="sess-recall")
            )
            rem_res = json.loads(
                omh_remember_handler({"action": "recall", "query": "checkout-api"}, session_id="sess-recall")
            )
        self.assertEqual(tool_res["status"], "found")
        self.assertEqual([r["record_id"] for r in tool_res["records"][:2]], [rec1_id, rec2_id])
        self.assertEqual([r["record_id"] for r in rem_res["records"][:2]], [rec1_id, rec2_id])

        # Correcting rec2 updates the live graph bitemporally so the new target recalls instead.
        with patch.dict(os.environ, {"OMH_HOME": str(self.omh_home), "HERMES_HOME": str(self.hermes_home)}):
            corr = json.loads(
                omh_memory_handler(
                    {
                        "action": "correct",
                        "record_id": rec2_id,
                        "summary": "redis-primary is deployed to tokyo-az2.",
                    },
                    session_id="sess-recall",
                )
            )
        self.assertEqual(corr["status"], "corrected", corr)
        rec2_new_id = str(corr["record_id"])
        updated_neighbors = query_entity_neighbors(
            mem_dir, "checkout-api", [scope_key], active_only=True, no_disk_writes=True
        )
        self.assertIn(rec2_new_id, updated_neighbors["expanded_record_ids"])
        self.assertNotIn(rec2_id, updated_neighbors["expanded_record_ids"])

    def test_capture_survives_locked_or_readonly_graph_sqlite(self) -> None:
        self._start_provider("sess-locked")
        with patch(
            "omh.plugin_bundle.omh.tools.memory_tool.index_record_into_graph",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            cap = self._capture("sess-locked", "billing-api uses postgres-main.")
        self.assertEqual(cap["status"], "remembered", cap)

    def test_graph_expansion_never_bypasses_scope_expiry_archive_subject_or_principal_gates(self) -> None:
        now = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)
        allowed_scope = {"kind": "project", "ref": self.project_identity}
        foreign_scope_ref = "repo:foreign-secret-proj"

        specs = [
            _record(
                "rec_seed",
                "checkout-api depends on redis-primary for locks.",
                approved_at="2026-05-01T10:00:00Z",
                scope_ref=self.project_identity,
            ),
            _record(
                "rec_valid_hop",
                "redis-primary is deployed to seoul-az1.",
                approved_at="2026-05-02T10:00:00Z",
                scope_ref=self.project_identity,
            ),
            _record(
                "rec_expired_hop",
                "redis-primary is owned by legacy-ops.",
                approved_at="2026-05-02T10:00:00Z",
                scope_ref=self.project_identity,
                retention_class="volatile",
                expires_at="2026-05-10T00:00:00Z",
            ),
            _record(
                "rec_archived_hop",
                "redis-primary uses old-sentinel.",
                approved_at="2026-05-02T10:00:00Z",
                scope_ref=self.project_identity,
                attention_tier="archive",
            ),
            _record(
                "rec_subj_old",
                "redis-primary is configured as mode-legacy.",
                approved_at="2026-05-01T11:00:00Z",
                scope_ref=self.project_identity,
                subject="redis-mode",
            ),
            _record(
                "rec_subj_new",
                "Cache mode switched to cluster-v2.",
                approved_at="2026-05-05T11:00:00Z",
                scope_ref=self.project_identity,
                subject="redis-mode",
            ),
            _record(
                "rec_foreign_hop",
                "redis-primary is hosted on secret-cluster.",
                approved_at="2026-05-02T10:00:00Z",
                scope_ref=foreign_scope_ref,
            ),
        ]
        _write_fixture_records(self.omh_home, specs)
        _write_v3_principal_record(
            self.omh_home,
            record_id="rec_v3_hop",
            summary="redis-primary is managed by alice-private.",
            scope_kind="project",
            scope_ref=self.project_identity,
        )

        # Even if a malicious/stale graph.sqlite somehow contains edges for ALL of those records,
        # select_memory_recall MUST still gate them strictly!
        mem_dir = self.omh_home / "memory"
        scope_key = f"project:{self.project_identity}"
        upsert_entity_edge(
            mem_dir, scope_key=scope_key, src_entity="checkout-api", relation="depends_on",
            dst_entity="redis-primary", record_id="rec_seed", valid_from="2026-05-01T10:00:00Z",
        )
        for rid, rel, dst in (
            ("rec_valid_hop", "deployed_to", "seoul-az1"),
            ("rec_expired_hop", "owned_by", "legacy-ops"),
            ("rec_archived_hop", "uses", "old-sentinel"),
            ("rec_subj_old", "configured_as", "mode-legacy"),
            ("rec_v3_hop", "owned_by", "alice-private"),
        ):
            upsert_entity_edge(
                mem_dir, scope_key=scope_key, src_entity="redis-primary", relation=rel,
                dst_entity=dst, record_id=rid, valid_from="2026-05-02T10:00:00Z",
            )
        upsert_entity_edge(
            mem_dir, scope_key=f"project:{foreign_scope_ref}", src_entity="redis-primary",
            relation="deployed_to", dst_entity="secret-cluster", record_id="rec_foreign_hop",
            valid_from="2026-05-02T10:00:00Z",
        )

        snapshot = read_record_store_snapshot((self.omh_home,), write_cache=False)
        selection = select_memory_recall(
            list(snapshot.records),
            "checkout-api",
            allowed_scopes=[allowed_scope, {"kind": "user-global", "ref": "default"}],
            required_scope_kinds=("project",),
            inspection=False,
            review_resolver=snapshot.reviews,
            operation_states=snapshot.operation_states,
            usage=snapshot.usage,
            pins=set(snapshot.pins),
            executor_target="hermes",
            now=now,
            memory_dirs=snapshot.memory_dirs,
            record_memory_dirs=dict(snapshot.record_memory_dirs),
            write_cache=False,
        )
        included_ids = [str(item["record_id"]) for item in selection.pack["included_records"]]
        self.assertEqual(included_ids, ["rec_seed", "rec_valid_hop"])
        self.assertTrue(selection.configuration.get("graph_expansion"))
        hop_item = selection.pack["included_records"][1]
        self.assertEqual(hop_item["ranking"]["graph_hop"], 1)
        self.assertTrue(hop_item["ranking"]["graph_rescued"])

    def test_absent_graph_sqlite_keeps_selector_byte_identical(self) -> None:
        now = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)
        _write_fixture_records(
            self.omh_home,
            [
                _record(
                    "rec_a",
                    "checkout-api depends on redis-primary for locks.",
                    approved_at="2026-05-01T10:00:00Z",
                    scope_ref=self.project_identity,
                ),
                _record(
                    "rec_b",
                    "redis-primary is deployed to seoul-az1.",
                    approved_at="2026-05-02T10:00:00Z",
                    scope_ref=self.project_identity,
                ),
            ],
        )
        snapshot = read_record_store_snapshot((self.omh_home,), write_cache=False)
        self.assertFalse(graph_db_path(self.omh_home / "memory").exists())
        common_kwargs = {
            "allowed_scopes": [{"kind": "project", "ref": self.project_identity}],
            "required_scope_kinds": ("project",),
            "inspection": False,
            "review_resolver": snapshot.reviews,
            "operation_states": snapshot.operation_states,
            "usage": snapshot.usage,
            "pins": set(snapshot.pins),
            "executor_target": "hermes",
            "now": now,
            "write_cache": False,
        }
        without_dirs = select_memory_recall(list(snapshot.records), "checkout-api", **common_kwargs)
        with_dirs = select_memory_recall(
            list(snapshot.records),
            "checkout-api",
            memory_dirs=snapshot.memory_dirs,
            record_memory_dirs=dict(snapshot.record_memory_dirs),
            **common_kwargs,
        )
        self.assertEqual(without_dirs.configuration_id, with_dirs.configuration_id)
        self.assertNotIn("graph_expansion", with_dirs.configuration)
        self.assertEqual(without_dirs.pack, with_dirs.pack)

    def test_readonly_and_live_recall_create_zero_shm_on_clean_and_warm_wal_graph(self) -> None:
        now = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)
        records = _write_fixture_records(
            self.omh_home,
            [
                _record(
                    "rec_a",
                    "checkout-api depends on redis-primary for locks.",
                    approved_at="2026-05-01T10:00:00Z",
                    scope_ref=self.project_identity,
                ),
                _record(
                    "rec_b",
                    "redis-primary is deployed to seoul-az1.",
                    approved_at="2026-05-02T10:00:00Z",
                    scope_ref=self.project_identity,
                ),
            ],
        )
        mem_dir = self.omh_home / "memory"
        sync_records_to_graph(mem_dir, records, rebuild=True, recorded_at=now)
        db_path = graph_db_path(mem_dir)
        wal_path = Path(f"{db_path}-wal")
        shm_path = Path(f"{db_path}-shm")
        self.assertTrue(db_path.is_file())
        self.assertFalse(wal_path.exists())
        self.assertFalse(shm_path.exists())

        before_db_bytes = db_path.read_bytes()
        snapshot = read_record_store_snapshot((self.omh_home,), write_cache=False)
        sel = select_memory_recall(
            list(snapshot.records),
            "checkout-api",
            allowed_scopes=[{"kind": "project", "ref": self.project_identity}],
            required_scope_kinds=("project",),
            review_resolver=snapshot.reviews,
            operation_states=snapshot.operation_states,
            now=now,
            memory_dirs=snapshot.memory_dirs,
            record_memory_dirs=dict(snapshot.record_memory_dirs),
            write_cache=False,
        )
        self.assertEqual([r["record_id"] for r in sel.pack["included_records"]], ["rec_a", "rec_b"])
        self.assertFalse(wal_path.exists())
        self.assertFalse(shm_path.exists())
        self.assertEqual(db_path.read_bytes(), before_db_bytes)

        # Warm -wal sidecar present: recall MUST NOT create -shm and degrades cleanly to lexical.
        wal_path.write_bytes(b"warm-wal-marker")
        try:
            warm_sel = select_memory_recall(
                list(snapshot.records),
                "checkout-api",
                allowed_scopes=[{"kind": "project", "ref": self.project_identity}],
                required_scope_kinds=("project",),
                review_resolver=snapshot.reviews,
                operation_states=snapshot.operation_states,
                now=now,
                memory_dirs=snapshot.memory_dirs,
                record_memory_dirs=dict(snapshot.record_memory_dirs),
                write_cache=False,
            )
            self.assertEqual([r["record_id"] for r in warm_sel.pack["included_records"]], ["rec_a"])
            self.assertFalse(shm_path.exists())
            self.assertEqual(db_path.read_bytes(), before_db_bytes)
        finally:
            wal_path.unlink()

    def test_background_dreaming_mode_emits_zero_status_lines_and_refreshes_graph_on_session_end(self) -> None:
        # Configure dreaming_mode: background and a nearly-full MEMORY.md so triggers fire.
        (self.hermes_home / "config.yaml").write_text(
            "memory:\n  provider: omh\nplugins:\n  entries:\n    omh:\n      settings:\n        dreaming_mode: background\n",
            encoding="utf-8",
        )
        (self.hermes_home / "memories").mkdir(parents=True, exist_ok=True)
        (self.hermes_home / "memories" / "MEMORY.md").write_text("x" * 2100, encoding="utf-8")

        # Seed a prior consolidation.json from reminder mode — background mode MUST NOT overwrite it!
        brief_file = consolidation_path(self.omh_home, self.hermes_home)
        brief_file.parent.mkdir(parents=True, exist_ok=True)
        prior_brief = {
            "schema_version": DREAMING_HANDOFF_SCHEMA_VERSION,
            "due": True,
            "trigger": "turn",
            "raised_at": "2026-05-01T00:00:00Z",
            "reasons": ["turn_interval_reached:5/5"],
            "requested_of_executor": [],
        }
        brief_file.write_text(json.dumps(prior_brief, sort_keys=True), encoding="utf-8")
        prior_bytes = brief_file.read_bytes()

        # Seed approved records in this project scope (NO graph.sqlite yet) + an unrelated scope in graph.sqlite.
        _write_fixture_records(
            self.omh_home,
            [
                _record(
                    "rec_bg_1",
                    "worker-api depends on kafka-main for events.",
                    approved_at="2026-05-01T10:00:00Z",
                    scope_ref=self.project_identity,
                ),
                _record(
                    "rec_bg_2",
                    "kafka-main is deployed to us-east-1.",
                    approved_at="2026-05-02T10:00:00Z",
                    scope_ref=self.project_identity,
                ),
            ],
        )
        mem_dir = self.omh_home / "memory"
        upsert_entity_edge(
            mem_dir,
            scope_key="project:repo:other-untouched",
            src_entity="legacy-svc",
            relation="uses",
            dst_entity="erlang",
            record_id="rec_other",
            valid_from="2026-05-01T00:00:00Z",
        )

        status_lines: list[str] = []
        provider = self._start_provider("sess-bg", status_callback=status_lines.append)
        for turn in range(1, DEFAULT_TURN_INTERVAL + 1):
            provider.on_turn_start(turn, "keep going")
            pack = provider.prefetch("keep going")
            self.assertNotIn("<memory_consolidation", pack)
        provider.on_pre_compress([{"role": "user", "content": "hi"}])

        # Explicit evaluation still sees triggers under background mode without mutating consolidation.json.
        evaluated = provider.consolidation_due(trigger="manual")
        self.assertEqual(evaluated["mode"], "background")
        self.assertTrue(evaluated["due"])
        self.assertTrue(evaluated["reasons"])

        provider.on_session_end()
        provider.shutdown()

        # Zero 💤 status lines emitted and consolidation.json was untouched!
        self.assertEqual([line for line in status_lines if "💤" in line], [])
        self.assertEqual(brief_file.read_bytes(), prior_bytes)

        # Session-end / shutdown quietly refreshed graph.sqlite for this session's scope AND kept unrelated scopes!
        scope_key = f"project:{self.project_identity}"
        res = query_entity_neighbors(mem_dir, "worker-api", [scope_key], active_only=True, no_disk_writes=True)
        self.assertIn("rec_bg_1", res["direct_record_ids"])
        self.assertIn("rec_bg_2", res["expanded_record_ids"])

        other = query_entity_neighbors(
            mem_dir, "legacy-svc", ["project:repo:other-untouched"], active_only=True, no_disk_writes=True
        )
        self.assertEqual(other["record_ids"], ["rec_other"])

        # Locked graph.sqlite during session_end / shutdown is caught cleanly via _safely.
        provider2 = self._start_provider("sess-bg-lock")
        with patch(
            "omh.plugin_bundle.omh.memory_provider.sync_records_to_graph",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            provider2.on_session_end()
            provider2.shutdown()
        self.assertTrue(any(f["op"] == "memory_graph" for f in provider2._write_failures))

    def test_v3_principal_bound_records_are_never_written_into_shared_graph(self) -> None:
        # 1. Direct index_record_into_graph refuses v3 principal-bound records.
        v3_rec = _write_v3_principal_record(
            self.omh_home,
            record_id="rec_v3_priv",
            summary="private-app uses haskell.",
            scope_kind="user-global",
            scope_ref="default",
        )
        mem_dir = self.omh_home / "memory"
        res = index_record_into_graph(mem_dir, v3_rec)
        self.assertFalse(res["ingested"])
        self.assertFalse(graph_db_path(mem_dir).exists())

        # 2. Session-end / shutdown sync indexes eligible v2 records and NEVER indexes v3 principal-bound records.
        _write_fixture_records(
            self.omh_home,
            [
                _record(
                    "rec_v2_pub",
                    "public-api uses fastapi.",
                    approved_at="2026-05-01T10:00:00Z",
                    scope_kind="user-global",
                    scope_ref="default",
                ),
            ],
        )
        provider = self._start_provider("sess-v3-guard")
        provider.on_session_end()
        provider.shutdown()

        db_path = graph_db_path(mem_dir)
        self.assertTrue(db_path.is_file())
        conn = sqlite3.connect(str(db_path))
        try:
            entities = {row[0] for row in conn.execute("SELECT canonical_name FROM entities").fetchall()}
            edge_records = {row[0] for row in conn.execute("SELECT record_id FROM edges").fetchall()}
        finally:
            conn.close()
        self.assertIn("public-api", entities)
        self.assertIn("rec_v2_pub", edge_records)
        self.assertNotIn("private-app", entities)
        self.assertNotIn("haskell", entities)
        self.assertNotIn("rec_v3_priv", edge_records)

        # 3. Live capture from a verified non-owner DM writes a v3 principal-bound record
        #    and NEVER indexes it into shared graph.sqlite.
        dm_store = self.root / ".omh-dm"
        dm_hermes = self.root / ".hermes-dm"
        dm_store.mkdir(parents=True, exist_ok=True)
        dm_hermes.mkdir(parents=True, exist_ok=True)
        (dm_hermes / ".env").write_text("SLACK_ALLOWED_USERS=U00000001,U01234567\n", encoding="utf-8")
        dm_provider = OmhMemoryProvider(dm_store, hermes_home=dm_hermes)
        dm_provider.initialize(
            "sess-dm-alice",
            hermes_home=str(dm_hermes),
            platform="slack",
            agent_context="primary",
            chat_type="dm",
            chat_id="D01234567",
            chat_name="Alice",
            user_id="U01234567",
            cwd=str(self.workspace),
        )
        with patch.dict(os.environ, {"OMH_HOME": str(dm_store), "HERMES_HOME": str(dm_hermes)}):
            dm_cap = json.loads(
                omh_memory_handler(
                    {"action": "capture", "summary": "alice-vault uses yubikey."},
                    session_id="sess-dm-alice",
                    cwd=str(self.workspace),
                )
            )
        self.assertEqual(dm_cap["status"], "remembered", dm_cap)
        saved_v3 = json.loads(
            (dm_store / "memory" / "records" / f"{dm_cap['record_id']}.json").read_text(encoding="utf-8")
        )
        self.assertEqual(saved_v3["schema_version"], PRINCIPAL_PROJECT_MEMORY_RECORD_SCHEMA_VERSION)
        dm_provider.on_session_end()
        dm_provider.shutdown()
        self.assertFalse(graph_db_path(dm_store / "memory").exists())

    def test_korean_live_capture_automatically_enables_1hop_prefetch_recall(self) -> None:
        self._start_provider("sess-ko-cap")
        cap1 = self._capture("sess-ko-cap", "알림서비스는 notif-queue 의존.")
        cap2 = self._capture("sess-ko-cap", "notif-queue는 seoul-k8s 배포.")
        self.assertEqual(cap1["status"], "remembered", cap1)
        self.assertEqual(cap2["status"], "remembered", cap2)

        reader = self._start_provider("sess-ko-recall")
        reader.on_turn_start(1, "알림서비스 배포 위치")
        pack = reader.prefetch("알림서비스 배포 위치")
        self.assertIn("알림서비스는 notif-queue 의존.", pack)
        self.assertIn("notif-queue는 seoul-k8s 배포.", pack)

    def test_natural_language_guidance_in_role_and_skills_matches_canonical_sources(self) -> None:
        role = next(r for r in role_definitions() if r.id == "memory-keeper")
        expected_role_md = role_file_markdown(role)
        repo_root = Path(__file__).resolve().parents[1]
        plugin_role_md = (repo_root / "src/plugin_bundle/omh/references/role-memory-keeper.md").read_text(encoding="utf-8")
        repo_role_md = (repo_root / "roles/memory-keeper.md").read_text(encoding="utf-8")
        self.assertEqual(plugin_role_md, expected_role_md)
        self.assertEqual(repo_role_md, expected_role_md)
        for anchor in (
            'omh_memory(action="capture", verbatim=..., wing=..., room=...)',
            'omh_memory(action="read", record_id=..., verbatim=True)',
            "omh memory reflect --apply",
            "omh memory export-wiki",
        ):
            self.assertIn(anchor, plugin_role_md)

        memory_new_md = (repo_root / "skills/omh-memory-new/SKILL.md").read_text(encoding="utf-8")
        memory_sync_md = (repo_root / "skills/omh-memory-sync/SKILL.md").read_text(encoding="utf-8")
        self.assertIn('omh_memory(action="capture", verbatim=..., wing=..., room=...)', memory_new_md)
        self.assertIn('omh_memory(action="read", record_id=..., verbatim=True)', memory_new_md)
        self.assertIn("omh memory reflect --apply", memory_sync_md)
        self.assertIn("omh memory export-wiki", memory_sync_md)


if __name__ == "__main__":
    unittest.main()
