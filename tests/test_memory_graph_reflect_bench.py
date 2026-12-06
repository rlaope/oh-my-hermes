"""Tests for bitemporal entity graph, offline memory reflect, background dreaming mode, and 3-axis benchmark."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from _cli_harness import run_cli
from _local_package import load_local_package
from _platform_support import requires_posix_permissions, requires_symlinks

load_local_package()

from omh.commands.main import build_parser  # noqa: E402
from omh.paths import resolve_paths  # noqa: E402
from omh.plugin_bundle.omh.memory_dreaming import (  # noqa: E402
    DEFAULT_DREAMING_MODE,
    DREAMING_HANDOFF_SCHEMA_VERSION,
    DREAMING_MODES,
    REFLECT_REPORT_SCHEMA_VERSION,
    configured_dreaming_mode,
    consolidation_path,
    consolidation_reasons,
    empty_dreaming_state,
    read_dreaming_mode_setting,
    read_latest_consolidation,
    read_latest_reflect_report,
    record_turn,
    reflect_report_path,
)
from omh.plugin_bundle.omh.memory_graph import (  # noqa: E402
    GRAPH_SCHEMA_VERSION,
    extract_entities_from_text,
    extract_relations_from_text,
    graph_db_path,
    ingest_record_to_graph,
    query_entity_neighbors,
    sync_records_to_graph,
    upsert_entity_edge,
)
from omh.workflows.memory_multisession_bench import (  # noqa: E402
    BENCHMARK_SCHEMA_VERSION,
    build_default_multisession_scenarios,
    run_multisession_benchmark,
)
from omh.workflows.memory_reflect import run_memory_reflect  # noqa: E402
from omh.workflows.memory_retrieval_fixtures import _record, materialize_fixture_record  # noqa: E402


def _write_fixture_records(omh_home: Path, specs: list[dict[str, object]]) -> None:
    records_dir = omh_home / "memory" / "records"
    reviews_dir = omh_home / "memory" / "reviews"
    records_dir.mkdir(parents=True, exist_ok=True)
    reviews_dir.mkdir(parents=True, exist_ok=True)
    for spec in specs:
        record, review = materialize_fixture_record(spec)
        (records_dir / f"{record['record_id']}.json").write_text(
            json.dumps(record, sort_keys=True), encoding="utf-8"
        )
        (reviews_dir / f"{review['review_id']}.json").write_text(
            json.dumps(review, sort_keys=True), encoding="utf-8"
        )


class BitemporalEntityGraphTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory(prefix="omh-graph-test-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.omh_home = self.root / ".omh"
        self.memory_dir = self.omh_home / "memory"

    def test_bitemporal_invalidation_and_as_of_vs_active_query(self) -> None:
        scope_key = "project:repo:demo-app"
        e1 = upsert_entity_edge(
            self.memory_dir,
            scope_key=scope_key,
            src_entity="runtime",
            relation="uses",
            dst_entity="python",
            record_id="rec_py",
            valid_from="2026-01-01T00:00:00Z",
        )
        e2 = upsert_entity_edge(
            self.memory_dir,
            scope_key=scope_key,
            src_entity="runtime",
            relation="uses",
            dst_entity="go",
            record_id="rec_go",
            valid_from="2026-03-01T00:00:00Z",
        )
        self.assertIsNotNone(e1)
        self.assertIsNotNone(e2)

        # Inspect SQLite rows directly to verify bitemporal invalidation columns.
        conn = sqlite3.connect(str(graph_db_path(self.memory_dir)))
        try:
            rows = {
                str(r[0]): {"record_id": r[1], "valid_from": r[2], "valid_to": r[3], "superseded_by": r[4]}
                for r in conn.execute(
                    "SELECT edge_id, record_id, valid_from, valid_to, superseded_by FROM edges"
                ).fetchall()
            }
        finally:
            conn.close()

        self.assertEqual(rows[str(e1)]["valid_to"], "2026-03-01T00:00:00Z")
        self.assertEqual(rows[str(e1)]["superseded_by"], e2)
        self.assertIsNone(rows[str(e2)]["valid_to"])
        self.assertIsNone(rows[str(e2)]["superseded_by"])

        # Active-only query returns only Go.
        active_res = query_entity_neighbors(
            self.memory_dir,
            "runtime",
            [scope_key],
            active_only=True,
            no_disk_writes=True,
        )
        self.assertEqual(active_res["schema_version"], GRAPH_SCHEMA_VERSION)
        self.assertEqual(active_res["record_ids"], ["rec_go"])

        # Historical point-in-time query recovers Python and excludes Go.
        hist_res = query_entity_neighbors(
            self.memory_dir,
            "runtime",
            [scope_key],
            as_of="2026-02-01T00:00:00Z",
            no_disk_writes=True,
        )
        self.assertEqual(hist_res["record_ids"], ["rec_py"])

        # Full history query with active_only=False returns both.
        all_res = query_entity_neighbors(
            self.memory_dir,
            "runtime",
            [scope_key],
            active_only=False,
            no_disk_writes=True,
        )
        self.assertEqual(set(all_res["record_ids"]), {"rec_py", "rec_go"})

    def test_one_hop_multihop_expansion_and_korean_extraction(self) -> None:
        scope_key = "project:repo:shop"
        records = [
            materialize_fixture_record(
                _record(
                    "rec_hop_a",
                    "checkout-api depends on redis-primary for locks.",
                    approved_at="2026-05-01T10:00:00Z",
                    scope_ref="repo:shop",
                )
            )[0],
            materialize_fixture_record(
                _record(
                    "rec_hop_b",
                    "redis-primary is deployed to seoul-az1.",
                    approved_at="2026-05-02T10:00:00Z",
                    scope_ref="repo:shop",
                )
            )[0],
            materialize_fixture_record(
                _record(
                    "rec_ko_1",
                    "알림서비스는 notif-queue 의존.",
                    approved_at="2026-05-03T10:00:00Z",
                    scope_ref="repo:shop",
                )
            )[0],
            materialize_fixture_record(
                _record(
                    "rec_ko_2",
                    "notif-queue는 seoul-k8s 배포.",
                    approved_at="2026-05-04T10:00:00Z",
                    scope_ref="repo:shop",
                )
            )[0],
        ]
        sync_stats = sync_records_to_graph(self.memory_dir, records, rebuild=True)
        self.assertEqual(sync_stats["records_synced"], 4)
        self.assertGreaterEqual(sync_stats["active_edge_count"], 4)

        en_res = query_entity_neighbors(self.memory_dir, ["checkout-api"], [scope_key], no_disk_writes=True)
        self.assertIn("rec_hop_a", en_res["direct_record_ids"])
        self.assertIn("rec_hop_b", en_res["expanded_record_ids"])
        self.assertEqual(en_res["record_ids"][:2], ["rec_hop_a", "rec_hop_b"])

        ko_res = query_entity_neighbors(self.memory_dir, "알림서비스 배포 위치", [scope_key], no_disk_writes=True)
        self.assertIn("rec_ko_1", ko_res["direct_record_ids"])
        self.assertIn("rec_ko_2", ko_res["expanded_record_ids"])

    def test_structured_triples_and_scope_isolation(self) -> None:
        rec_a = materialize_fixture_record(
            _record(
                "rec_scope_a",
                "Core gateway architecture note.",
                approved_at="2026-05-01T10:00:00Z",
                scope_ref="repo:alpha",
            )
        )[0]
        rec_b = materialize_fixture_record(
            _record(
                "rec_scope_b",
                "Foreign gateway architecture note.",
                approved_at="2026-05-02T10:00:00Z",
                scope_ref="repo:beta",
            )
        )[0]
        ingest_record_to_graph(self.memory_dir, rec_a, triples=[("gateway", "uses", "envoy")])
        ingest_record_to_graph(self.memory_dir, rec_b, triples=[("gateway", "uses", "nginx")])

        res_a = query_entity_neighbors(self.memory_dir, ["gateway"], ["project:repo:alpha"], no_disk_writes=True)
        res_b = query_entity_neighbors(self.memory_dir, ["gateway"], ["project:repo:beta"], no_disk_writes=True)
        self.assertEqual(res_a["record_ids"], ["rec_scope_a"])
        self.assertEqual(res_b["record_ids"], ["rec_scope_b"])
        # Empty scope keys fail closed.
        self.assertEqual(query_entity_neighbors(self.memory_dir, ["gateway"], [], no_disk_writes=True)["record_ids"], [])

    def test_credential_exclusion_never_indexes_secret_tokens(self) -> None:
        secret_text = (
            "payments-api uses sk-live-9f8e7d6c5b4a3210abcdef and ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456 "
            "with password=supersecretvalue and AKIAIOSFODNN7EXAMPLE"
        )
        entities = [name for name, _etype in extract_entities_from_text(secret_text)]
        triples = extract_relations_from_text(secret_text)
        joined = " ".join(entities + [part for t in triples for part in t])
        for forbidden in ("sk-live", "ghp_", "supersecretvalue", "akiaiosfodnn7example", "password"):
            self.assertNotIn(forbidden, joined)

        # Also verify explicit upsert rejects credential-like endpoints.
        edge_id = upsert_entity_edge(
            self.memory_dir,
            scope_key="project:repo:sec",
            src_entity="payments-api",
            relation="uses",
            dst_entity="sk-live-9f8e7d6c5b4a3210abcdef",
            record_id="rec_sec",
            valid_from="2026-05-01T00:00:00Z",
        )
        self.assertIsNone(edge_id)

    def test_no_disk_writes_creates_zero_shm_and_wal_files(self) -> None:
        upsert_entity_edge(
            self.memory_dir,
            scope_key="project:repo:ro",
            src_entity="api-server",
            relation="uses",
            dst_entity="uvicorn",
            record_id="rec_ro",
            valid_from="2026-05-01T00:00:00Z",
        )
        db_path = graph_db_path(self.memory_dir)
        wal_path = Path(f"{db_path}-wal")
        shm_path = Path(f"{db_path}-shm")
        # Ensure sidecars are absent after clean writer close.
        self.assertFalse(wal_path.exists())
        self.assertFalse(shm_path.exists())

        res = query_entity_neighbors(
            self.memory_dir,
            ["api-server"],
            ["project:repo:ro"],
            no_disk_writes=True,
        )
        self.assertEqual(res["record_ids"], ["rec_ro"])
        self.assertFalse(wal_path.exists())
        self.assertFalse(shm_path.exists())

    def test_operational_error_never_unlinks_active_db_while_corrupt_db_self_heals(self) -> None:
        upsert_entity_edge(
            self.memory_dir,
            scope_key="project:repo:op",
            src_entity="worker",
            relation="uses",
            dst_entity="celery",
            record_id="rec_op",
            valid_from="2026-05-01T00:00:00Z",
        )
        db_path = graph_db_path(self.memory_dir)
        before_bytes = db_path.read_bytes()

        with patch("omh.plugin_bundle.omh.memory_graph._init_schema", side_effect=sqlite3.OperationalError("database is locked")):
            with self.assertRaises(sqlite3.OperationalError):
                upsert_entity_edge(
                    self.memory_dir,
                    scope_key="project:repo:op",
                    src_entity="worker",
                    relation="uses",
                    dst_entity="dramatiq",
                    record_id="rec_op2",
                    valid_from="2026-05-02T00:00:00Z",
                )
        # DB must remain intact and unlinked!
        self.assertTrue(db_path.is_file())
        self.assertEqual(db_path.read_bytes(), before_bytes)

        # True corruption (non-SQLite bytes -> sqlite3.DatabaseError) self-heals cleanly.
        db_path.write_bytes(b"corrupted-not-a-sqlite-header-at-all")
        healed_id = upsert_entity_edge(
            self.memory_dir,
            scope_key="project:repo:op",
            src_entity="worker",
            relation="uses",
            dst_entity="dramatiq",
            record_id="rec_healed",
            valid_from="2026-05-03T00:00:00Z",
        )
        self.assertIsNotNone(healed_id)
        res = query_entity_neighbors(self.memory_dir, ["worker"], ["project:repo:op"], no_disk_writes=True)
        self.assertEqual(res["record_ids"], ["rec_healed"])

    @requires_symlinks
    @requires_posix_permissions
    def test_symlink_guards_and_0600_permissions(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        victim = outside / "victim.sqlite"
        victim.write_bytes(b"do-not-touch")
        victim.chmod(0o644)

        # 1. Symlinked memory_dir refused.
        linked_mem = self.root / "linked_omh" / "memory"
        linked_mem.parent.mkdir(parents=True)
        linked_mem.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(OSError):
            upsert_entity_edge(
                linked_mem,
                scope_key="project:repo:x",
                src_entity="api",
                relation="uses",
                dst_entity="grpc",
                record_id="r1",
            )

        # 2. Symlinked graph.sqlite, -wal, -shm refused on write & read.
        self.memory_dir.mkdir(parents=True)
        for suffix in ("", "-wal", "-shm"):
            target = Path(f"{graph_db_path(self.memory_dir)}{suffix}")
            target.symlink_to(victim)
            try:
                with self.assertRaises(OSError):
                    upsert_entity_edge(
                        self.memory_dir,
                        scope_key="project:repo:x",
                        src_entity="api",
                        relation="uses",
                        dst_entity="grpc",
                        record_id="r1",
                    )
                with self.assertRaises(OSError):
                    query_entity_neighbors(self.memory_dir, ["api"], ["project:repo:x"], no_disk_writes=True)
            finally:
                target.unlink()
        self.assertEqual(victim.read_bytes(), b"do-not-touch")
        self.assertEqual(stat.S_IMODE(victim.stat().st_mode), 0o644)

        # 3. Legitimate graph.sqlite gets 0o600 permissions.
        upsert_entity_edge(
            self.memory_dir,
            scope_key="project:repo:perm",
            src_entity="api",
            relation="uses",
            dst_entity="grpc",
            record_id="r_perm",
        )
        self.assertEqual(stat.S_IMODE(graph_db_path(self.memory_dir).stat().st_mode), 0o600)


class MemoryReflectAndBackgroundDreamingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory(prefix="omh-reflect-test-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.omh_home = self.root / ".omh"
        self.hermes_home = self.root / ".hermes"
        self.paths = resolve_paths(self.omh_home, self.hermes_home)

    def test_background_dreaming_mode_is_opt_in_and_preserves_existing_modes(self) -> None:
        self.assertEqual(DEFAULT_DREAMING_MODE, "reminder")
        self.assertIn("background", DREAMING_MODES)

        self.hermes_home.mkdir(parents=True, exist_ok=True)
        (self.hermes_home / "config.yaml").write_text(
            "plugins:\n  entries:\n    omh:\n      settings:\n        dreaming_mode: background\n",
            encoding="utf-8",
        )
        setting = read_dreaming_mode_setting(self.hermes_home)
        self.assertEqual(setting, {"mode": "background", "raw": "background", "recognized": True})
        self.assertEqual(configured_dreaming_mode(self.hermes_home), "background")

        # Triggers still compute reasons for background reflect runners.
        state = empty_dreaming_state()
        for _ in range(5):
            state = record_turn(state)
        reasons = consolidation_reasons(state, mode="background")
        self.assertTrue(any(r.startswith("turn_interval_reached") for r in reasons))

        # Attended-turn reminder brief is suppressed when mode is background.
        brief_path = consolidation_path(self.omh_home, self.hermes_home)
        brief_path.parent.mkdir(parents=True, exist_ok=True)
        brief_path.write_text(
            json.dumps(
                {
                    "schema_version": DREAMING_HANDOFF_SCHEMA_VERSION,
                    "due": True,
                    "trigger": "turn",
                    "raised_at": "2026-05-01T00:00:00Z",
                    "reasons": ["turn_interval_reached:5/5"],
                }
            ),
            encoding="utf-8",
        )
        self.assertIsNone(read_latest_consolidation(self.omh_home, self.hermes_home))
        self.assertIsNotNone(read_latest_consolidation(self.omh_home, self.hermes_home, mode="reminder"))

    def test_run_memory_reflect_duplicates_contradictions_dry_run_and_apply(self) -> None:
        now = datetime(2026, 6, 15, 12, 0, 0, tzinfo=timezone.utc)
        specs = [
            # Near-duplicate pair in same scope (Jaccard >= 0.65).
            _record(
                "rec_dup_1",
                "Staging canary deploys require checking p99 error budget before production release.",
                approved_at="2026-05-01T10:00:00Z",
                scope_ref="repo:app",
                tags=("deploy", "canary"),
            ),
            _record(
                "rec_dup_2",
                "Staging canary deploys require checking p99 error budget before production release now.",
                approved_at="2026-05-02T10:00:00Z",
                scope_ref="repo:app",
                tags=("deploy", "canary"),
            ),
            # Same text in another scope must NOT merge with repo:app.
            _record(
                "rec_dup_other_scope",
                "Staging canary deploys require checking p99 error budget before production release.",
                approved_at="2026-05-03T10:00:00Z",
                scope_ref="repo:other",
                tags=("deploy", "canary"),
            ),
            # Contradiction / state-transition pair (uses python -> uses go, same subject).
            _record(
                "rec_rt_py",
                "billing-service uses python.",
                approved_at="2026-05-01T09:00:00Z",
                scope_ref="repo:app",
                subject="billing-runtime",
            ),
            _record(
                "rec_rt_go",
                "billing-service uses go.",
                approved_at="2026-06-01T09:00:00Z",
                scope_ref="repo:app",
                subject="billing-runtime",
            ),
            # Expired volatile record for cleanup plan.
            _record(
                "rec_exp_1",
                "Temporary release freeze active for May.",
                approved_at="2026-05-01T09:00:00Z",
                scope_ref="repo:app",
                retention_class="volatile",
                expires_at="2026-05-10T00:00:00Z",
            ),
        ]
        _write_fixture_records(self.omh_home, specs)

        # Dry-run writes nothing to disk.
        dry_report = run_memory_reflect(self.paths, dry_run=True, apply_graph=True, now=now)
        self.assertEqual(dry_report["schema_version"], REFLECT_REPORT_SCHEMA_VERSION)
        self.assertTrue(dry_report["dry_run"])
        self.assertFalse(dry_report["written"])
        self.assertFalse(dry_report["graph"]["applied"])
        self.assertFalse(graph_db_path(self.paths.memory_dir).exists())
        self.assertFalse(reflect_report_path(self.omh_home, self.hermes_home).exists())

        # Duplicate cluster detected only within repo:app.
        self.assertEqual(len(dry_report["duplicate_clusters"]), 1)
        dup = dry_report["duplicate_clusters"][0]
        self.assertEqual(dup["scope_key"], "project:repo:app")
        self.assertEqual(dup["record_ids"], ["rec_dup_1", "rec_dup_2"])
        self.assertEqual(dup["recommended_keep"], "rec_dup_2")
        self.assertEqual(dup["recommended_retire"], ["rec_dup_1"])

        # Contradiction candidates detect both relation_transition and subject_conflict.
        kinds = {c["kind"] for c in dry_report["contradiction_candidates"]}
        self.assertIn("relation_transition", kinds)
        self.assertIn("subject_conflict", kinds)
        rel_cand = next(c for c in dry_report["contradiction_candidates"] if c["kind"] == "relation_transition")
        self.assertEqual(rel_cand["values"], ["python", "go"])
        self.assertEqual(rel_cand["recommended_active"], "rec_rt_go")
        self.assertEqual(rel_cand["recommended_supersede"], ["rec_rt_py"])

        # Cleanup plan catches expired record.
        cleanup = dry_report["reflect_summary"]["stale_expiring_cleanup_plan"]
        self.assertTrue(any(item["record_id"] == "rec_exp_1" and item["status"] == "expired" for item in cleanup))

        # Apply writes graph.sqlite and profiles/<slot>/reflect.json.
        applied = run_memory_reflect(self.paths, dry_run=False, apply_graph=True, now=now)
        self.assertFalse(applied["dry_run"])
        self.assertTrue(applied["written"])
        self.assertTrue(applied["graph"]["applied"])
        self.assertTrue(graph_db_path(self.paths.memory_dir).is_file())
        report_file = reflect_report_path(self.omh_home, self.hermes_home)
        self.assertTrue(report_file.is_file())
        loaded = read_latest_reflect_report(self.omh_home, self.hermes_home)
        self.assertIsNotNone(loaded)
        assert loaded is not None
        self.assertEqual(loaded["schema_version"], REFLECT_REPORT_SCHEMA_VERSION)
        self.assertEqual(loaded["graph"]["superseded_edge_count"], 1)

    def test_memory_reflect_cli_dry_run_and_apply(self) -> None:
        _write_fixture_records(
            self.omh_home,
            [
                _record(
                    "rec_cli_1",
                    "payments-api uses go.",
                    approved_at="2026-05-01T10:00:00Z",
                    scope_ref="repo:cli-demo",
                )
            ],
        )
        homes = ["--omh-home", str(self.omh_home), "--hermes-home", str(self.hermes_home)]
        status, stdout, stderr = run_cli([*homes, "memory", "reflect", "--json"])
        self.assertEqual(status, 0, stderr)
        payload = json.loads(stdout)
        self.assertEqual(payload["schema_version"], REFLECT_REPORT_SCHEMA_VERSION)
        self.assertTrue(payload["dry_run"])
        self.assertFalse(payload["written"])

        status2, stdout2, stderr2 = run_cli([*homes, "memory", "reflect", "--apply", "--json"])
        self.assertEqual(status2, 0, stderr2)
        payload2 = json.loads(stdout2)
        self.assertFalse(payload2["dry_run"])
        self.assertTrue(payload2["written"])
        self.assertTrue(reflect_report_path(self.omh_home, self.hermes_home).is_file())


class MultiSessionBenchmarkTests(unittest.TestCase):
    def test_multisession_benchmark_3_axis_schema_and_passing_thresholds(self) -> None:
        scenarios = build_default_multisession_scenarios()
        self.assertGreaterEqual(len(scenarios), 20)

        report = run_multisession_benchmark()
        self.assertEqual(report["schema_version"], BENCHMARK_SCHEMA_VERSION)
        self.assertTrue(report["passed"], json.dumps([s for s in report["scenarios"] if not s["passed"]], indent=2))
        self.assertEqual(report["scenario_count"], len(scenarios))

        # Axis 1: Accuracy
        acc = report["accuracy"]
        self.assertGreaterEqual(acc["recall_at_k"], 0.95)
        self.assertGreaterEqual(acc["mrr"], 0.95)
        self.assertEqual(acc["multi_session_fact_accuracy"], 1.0)
        self.assertEqual(acc["temporal_update_accuracy"], 1.0)
        self.assertEqual(acc["temporal_as_of_accuracy"], 1.0)
        self.assertEqual(acc["multihop_graph_accuracy"], 1.0)
        self.assertEqual(acc["bilingual_ko_en_accuracy"], 1.0)
        self.assertEqual(acc["scope_isolation_pass_rate"], 1.0)
        self.assertEqual(acc["failed_scenarios"], 0)

        # Axis 2: Latency
        lat = report["latency_ms"]
        self.assertEqual(lat["samples_count"], len(scenarios))
        self.assertGreaterEqual(lat["p50"], 0.0)
        self.assertGreaterEqual(lat["p95"], lat["p50"])
        self.assertGreaterEqual(lat["max"], lat["p95"])

        # Axis 3: Token Cost
        cost = report["token_cost"]
        self.assertEqual(cost["formula"], "chars / 4")
        self.assertGreater(cost["total_chars"], 0)
        self.assertAlmostEqual(cost["total_estimated_tokens"], round(cost["total_chars"] / 4.0, 2), places=2)
        self.assertGreater(cost["avg_estimated_tokens_per_pack"], 0.0)

    def test_memory_benchmark_and_reflect_parser_and_cli(self) -> None:
        for argv, handler_name in (
            (["memory", "reflect"], "cmd_memory_reflect"),
            (["memory", "reflect", "--apply", "--json"], "cmd_memory_reflect"),
            (["memory", "benchmark"], "cmd_memory_benchmark"),
            (["memory", "benchmark", "--json"], "cmd_memory_benchmark"),
        ):
            with self.subTest(argv=argv):
                args = build_parser().parse_args(argv)
                self.assertEqual(args.func.__name__, handler_name)

        with TemporaryDirectory(prefix="omh-bench-cli-") as tmp:
            out_file = Path(tmp) / "bench.json"
            status, stdout, stderr = run_cli(["memory", "benchmark", "--json", "--output", str(out_file)])
            self.assertEqual(status, 0, stderr)
            payload = json.loads(stdout)
            self.assertEqual(payload["schema_version"], BENCHMARK_SCHEMA_VERSION)
            self.assertTrue(payload["passed"])
            self.assertTrue(out_file.is_file())
            self.assertEqual(json.loads(out_file.read_text(encoding="utf-8"))["scenario_count"], payload["scenario_count"])


if __name__ == "__main__":
    unittest.main()
