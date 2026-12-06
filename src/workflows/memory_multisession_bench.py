"""Multi-session 3-axis memory benchmark harness (Accuracy, Latency, Token Cost).

Inspired by LongMemEval, LoCoMo, and Hindsight AMB, adapted strictly to OMH's
offline deterministic memory engine and bitemporal entity graph:

1. Accuracy:
   - Recall@K and MRR over multi-session developer memory scenarios.
   - Temporal state-update accuracy (newer state beats superseded value, and
     bitemporal ``as_of`` historical query recovers the prior value).
   - 1-hop entity-graph multi-hop retrieval (bridging indirect entity links).
   - Korean / English / mixed developer dialogue replay.
   - Strict scope-isolation and lifecycle-exclusion negative checks.
2. Latency:
   - P50 / P95 / mean / max recall latency in milliseconds (``time.perf_counter``).
3. Token Cost:
   - Exact rendered pack character count and estimated token budget (``chars / 4``).

Runs completely offline with zero LLM or network calls inside isolated
temporary OMH stores.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from typing import Any

from ..plugin_bundle.omh.memory_governance import DEADLINE_RESOLVED, resolve_record_expiry_deadline
from ..plugin_bundle.omh.memory_graph import (
    query_entity_neighbors,
    scope_key_for_record,
    scope_key_for_scope,
    sync_records_to_graph,
)
from ..plugin_bundle.omh.memory_recall_selector import select_memory_recall
from ..plugin_bundle.omh.memory_recall_support import _record_attention_tier
from ..plugin_bundle.omh.memory_records import read_record_store_snapshot
from .memory_retrieval_fixtures import _record, materialize_fixture_record

BENCHMARK_SCHEMA_VERSION = "omh_memory_multisession_benchmark/v1"
BENCHMARK_CORPUS_VERSION = "omh-multisession-bench/v1"
BENCHMARK_CLOCK = datetime(2031, 6, 15, 12, 0, 0, tzinfo=timezone.utc)
BENCHMARK_CLOCK_ISO = "2031-06-15T12:00:00Z"

ACTIVE_PROJECT_REF = "repo:bench-active-project"
OTHER_PROJECT_REF = "repo:bench-foreign-project"
ACTIVE_THREAD_REF = "session-active-42"
OTHER_THREAD_REF = "session-foreign-99"


def _bench_record(
    record_id: str,
    summary: str,
    *,
    approved_at: str,
    tags: tuple[str, ...] = (),
    record_type: str = "fact",
    scope_kind: str = "project",
    scope_ref: str = ACTIVE_PROJECT_REF,
    subject: str = "",
    retention_class: str = "standard",
    expires_at: str = "",
    attention_tier: str = "active",
    superseded_by: str = "",
) -> dict[str, object]:
    return _record(
        record_id,
        summary,
        approved_at=approved_at,
        tags=tags,
        record_type=record_type,
        scope_kind=scope_kind,
        scope_ref=scope_ref,
        subject=subject,
        retention_class=retention_class,
        expires_at=expires_at,
        attention_tier=attention_tier,
        superseded_by=superseded_by,
    )


def _noise_records(prefix: str) -> tuple[dict[str, object], ...]:
    return (
        _bench_record(
            f"{prefix}_noise_1",
            "Design team uses Figma for quarterly icon refreshes.",
            approved_at="2031-05-01T09:00:00Z",
            tags=("design", "icons"),
        ),
        _bench_record(
            f"{prefix}_noise_2",
            "Marketing handbook lives in docs/brand-voice.md.",
            approved_at="2031-05-03T10:00:00Z",
            tags=("docs", "marketing"),
        ),
        _bench_record(
            f"{prefix}_noise_3",
            "Weekly retrospective runs every Thursday at 16:00 KST.",
            approved_at="2031-05-05T11:00:00Z",
            tags=("ceremony", "retro"),
        ),
    )


def build_default_multisession_scenarios() -> tuple[dict[str, Any], ...]:
    """Return >= 20 deterministic multi-session developer memory scenarios."""
    default_scopes = (
        {"kind": "project", "ref": ACTIVE_PROJECT_REF},
        {"kind": "user-global", "ref": "default"},
    )
    return (
        # --- Category A: Multi-session fact & preference retrieval (5) ---
        {
            "scenario_id": "ms_pref_editor",
            "category": "multi_session_fact",
            "query": "Which editor and formatter setup does the user prefer?",
            "allowed_scopes": default_scopes,
            "k": 5,
            "expected_ids": ("rec_pref_editor",),
            "records": (
                *_noise_records("s1"),
                _bench_record(
                    "rec_pref_editor",
                    "User prefers Neovim with ruff formatter for Python repositories.",
                    approved_at="2031-05-02T08:00:00Z",
                    tags=("editor", "formatter", "preference"),
                    scope_kind="user-global",
                    scope_ref="default",
                ),
            ),
        },
        {
            "scenario_id": "ms_arch_pgvector",
            "category": "multi_session_fact",
            "query": "What vector index storage did we choose for embeddings?",
            "allowed_scopes": default_scopes,
            "k": 5,
            "expected_ids": ("rec_arch_pgvector",),
            "records": (
                *_noise_records("s2"),
                _bench_record(
                    "rec_arch_pgvector",
                    "search-service decided to use pgvector on PostgreSQL for embeddings storage.",
                    approved_at="2031-05-06T12:00:00Z",
                    tags=("architecture", "embeddings", "pgvector"),
                    record_type="decision",
                ),
            ),
        },
        {
            "scenario_id": "ms_incident_redis_pool",
            "category": "multi_session_fact",
            "query": "How did we fix the Redis connection pool exhaustion incident?",
            "allowed_scopes": default_scopes,
            "k": 5,
            "expected_ids": ("rec_inc_redis",),
            "records": (
                *_noise_records("s3"),
                _bench_record(
                    "rec_inc_redis",
                    "Redis connection pool exhaustion under traffic spikes is fixed by capping max_connections=64 and enabling socket_keepalive.",
                    approved_at="2031-05-08T14:30:00Z",
                    tags=("incident", "redis", "pool"),
                    record_type="lesson",
                ),
            ),
        },
        {
            "scenario_id": "ms_deploy_canary",
            "category": "multi_session_fact",
            "query": "What is our staging canary rollout procedure before production deploy?",
            "allowed_scopes": default_scopes,
            "k": 5,
            "expected_ids": ("rec_proc_canary",),
            "records": (
                *_noise_records("s4"),
                _bench_record(
                    "rec_proc_canary",
                    "Before production deploy, run staging canary rollout at 10 percent traffic for 15 minutes and check p99 error budget.",
                    approved_at="2031-05-09T15:00:00Z",
                    tags=("deploy", "canary", "staging"),
                    record_type="procedure",
                ),
            ),
        },
        {
            "scenario_id": "ms_service_ownership",
            "category": "multi_session_fact",
            "query": "Who owns ledger-service?",
            "allowed_scopes": default_scopes,
            "k": 5,
            "expected_ids": ("rec_owner_ledger",),
            "records": (
                *_noise_records("s5"),
                _bench_record(
                    "rec_owner_ledger",
                    "ledger-service is owned by FinOpsTeam and requires two reviewers on schema changes.",
                    approved_at="2031-05-10T09:00:00Z",
                    tags=("ownership", "ledger-service"),
                ),
            ),
        },
        # --- Category B: Temporal state-update accuracy + as_of historical recovery (5) ---
        {
            "scenario_id": "temporal_runtime_update",
            "category": "temporal_state_update",
            "query": "What runtime does billing-service use right now?",
            "allowed_scopes": default_scopes,
            "k": 5,
            "expected_ids": ("rec_billing_go",),
            "expected_top_id": "rec_billing_go",
            "superseded_id": "rec_billing_py",
            "as_of": "2031-05-15T00:00:00Z",
            "expected_as_of_ids": ("rec_billing_py",),
            "forbidden_as_of_ids": ("rec_billing_go",),
            "records": (
                *_noise_records("t1"),
                _bench_record(
                    "rec_billing_py",
                    "billing-service uses python for invoice calculation.",
                    approved_at="2031-05-01T10:00:00Z",
                    tags=("billing-service", "runtime"),
                    subject="billing-runtime",
                ),
                _bench_record(
                    "rec_billing_go",
                    "billing-service uses go for invoice calculation.",
                    approved_at="2031-06-01T10:00:00Z",
                    tags=("billing-service", "runtime"),
                    subject="billing-runtime",
                ),
            ),
        },
        {
            "scenario_id": "temporal_db_migration",
            "category": "temporal_state_update",
            "query": "What database does orders-api use currently?",
            "allowed_scopes": default_scopes,
            "k": 5,
            "expected_ids": ("rec_orders_pg",),
            "expected_top_id": "rec_orders_pg",
            "superseded_id": "rec_orders_mysql",
            "as_of": "2031-05-12T00:00:00Z",
            "expected_as_of_ids": ("rec_orders_mysql",),
            "forbidden_as_of_ids": ("rec_orders_pg",),
            "records": (
                *_noise_records("t2"),
                _bench_record(
                    "rec_orders_mysql",
                    "orders-api uses mysql as primary datastore.",
                    approved_at="2031-05-02T10:00:00Z",
                    tags=("orders-api", "database"),
                    subject="orders-db",
                ),
                _bench_record(
                    "rec_orders_pg",
                    "orders-api uses postgres as primary datastore.",
                    approved_at="2031-06-02T10:00:00Z",
                    tags=("orders-api", "database"),
                    subject="orders-db",
                ),
            ),
        },
        {
            "scenario_id": "temporal_deploy_region",
            "category": "temporal_state_update",
            "query": "Where is search-worker deployed right now?",
            "allowed_scopes": default_scopes,
            "k": 5,
            "expected_ids": ("rec_worker_seoul",),
            "expected_top_id": "rec_worker_seoul",
            "superseded_id": "rec_worker_us",
            "as_of": "2031-05-14T00:00:00Z",
            "expected_as_of_ids": ("rec_worker_us",),
            "forbidden_as_of_ids": ("rec_worker_seoul",),
            "records": (
                *_noise_records("t3"),
                _bench_record(
                    "rec_worker_us",
                    "search-worker is deployed to us-east-1.",
                    approved_at="2031-05-03T10:00:00Z",
                    tags=("search-worker", "region"),
                    subject="search-worker-region",
                ),
                _bench_record(
                    "rec_worker_seoul",
                    "search-worker is deployed to ap-northeast-2.",
                    approved_at="2031-06-03T10:00:00Z",
                    tags=("search-worker", "region"),
                    subject="search-worker-region",
                ),
            ),
        },
        {
            "scenario_id": "temporal_owner_handoff",
            "category": "temporal_state_update",
            "query": "Who owns auth-gateway right now?",
            "allowed_scopes": default_scopes,
            "k": 5,
            "expected_ids": ("rec_auth_bob",),
            "expected_top_id": "rec_auth_bob",
            "superseded_id": "rec_auth_alice",
            "as_of": "2031-05-16T00:00:00Z",
            "expected_as_of_ids": ("rec_auth_alice",),
            "forbidden_as_of_ids": ("rec_auth_bob",),
            "records": (
                *_noise_records("t4"),
                _bench_record(
                    "rec_auth_alice",
                    "auth-gateway is owned by Alice.",
                    approved_at="2031-05-04T10:00:00Z",
                    tags=("auth-gateway", "owner"),
                    subject="auth-gateway-owner",
                ),
                _bench_record(
                    "rec_auth_bob",
                    "auth-gateway is owned by Bob.",
                    approved_at="2031-06-04T10:00:00Z",
                    tags=("auth-gateway", "owner"),
                    subject="auth-gateway-owner",
                ),
            ),
        },
        {
            "scenario_id": "temporal_config_switch",
            "category": "temporal_state_update",
            "query": "What is release-branch configured as recently?",
            "allowed_scopes": default_scopes,
            "k": 5,
            "expected_ids": ("rec_branch_main",),
            "expected_top_id": "rec_branch_main",
            "superseded_id": "rec_branch_dev",
            "as_of": "2031-05-18T00:00:00Z",
            "expected_as_of_ids": ("rec_branch_dev",),
            "forbidden_as_of_ids": ("rec_branch_main",),
            "records": (
                *_noise_records("t5"),
                _bench_record(
                    "rec_branch_dev",
                    "release-branch is configured as develop.",
                    approved_at="2031-05-05T10:00:00Z",
                    tags=("release-branch", "git"),
                    subject="release-branch",
                ),
                _bench_record(
                    "rec_branch_main",
                    "release-branch is configured as main.",
                    approved_at="2031-06-05T10:00:00Z",
                    tags=("release-branch", "git"),
                    subject="release-branch",
                ),
            ),
        },
        # --- Category C: 1-hop entity-graph multi-hop retrieval (5) ---
        {
            "scenario_id": "multihop_service_to_region",
            "category": "multihop_graph",
            "query": "checkout-api infrastructure details",
            "allowed_scopes": default_scopes,
            "k": 6,
            "expected_ids": ("rec_mh1_hop1", "rec_mh1_hop2"),
            "expected_graph_expanded_id": "rec_mh1_hop2",
            "records": (
                *_noise_records("mh1"),
                _bench_record(
                    "rec_mh1_hop1",
                    "checkout-api depends on redis-primary for cart locks.",
                    approved_at="2031-05-10T10:00:00Z",
                    tags=("checkout-api",),
                ),
                _bench_record(
                    "rec_mh1_hop2",
                    "redis-primary is deployed to seoul-az1.",
                    approved_at="2031-05-11T10:00:00Z",
                    tags=("redis-primary",),
                ),
            ),
        },
        {
            "scenario_id": "multihop_worker_to_owner",
            "category": "multihop_graph",
            "query": "invoice-worker upstream contact",
            "allowed_scopes": default_scopes,
            "k": 6,
            "expected_ids": ("rec_mh2_hop1", "rec_mh2_hop2"),
            "expected_graph_expanded_id": "rec_mh2_hop2",
            "records": (
                *_noise_records("mh2"),
                _bench_record(
                    "rec_mh2_hop1",
                    "invoice-worker depends on kafka-bus for settlement events.",
                    approved_at="2031-05-10T10:00:00Z",
                    tags=("invoice-worker",),
                ),
                _bench_record(
                    "rec_mh2_hop2",
                    "kafka-bus is owned by PlatformTeam.",
                    approved_at="2031-05-11T10:00:00Z",
                    tags=("kafka-bus",),
                ),
            ),
        },
        {
            "scenario_id": "multihop_console_to_crypto",
            "category": "multihop_graph",
            "query": "web-console signing algorithm",
            "allowed_scopes": default_scopes,
            "k": 6,
            "expected_ids": ("rec_mh3_hop1", "rec_mh3_hop2"),
            "expected_graph_expanded_id": "rec_mh3_hop2",
            "records": (
                *_noise_records("mh3"),
                _bench_record(
                    "rec_mh3_hop1",
                    "web-console depends on token-broker for session login.",
                    approved_at="2031-05-10T10:00:00Z",
                    tags=("web-console",),
                ),
                _bench_record(
                    "rec_mh3_hop2",
                    "token-broker uses ed25519 keys.",
                    approved_at="2031-05-11T10:00:00Z",
                    tags=("token-broker",),
                ),
            ),
        },
        {
            "scenario_id": "multihop_etl_to_format",
            "category": "multihop_graph",
            "query": "etl-runner table format",
            "allowed_scopes": default_scopes,
            "k": 6,
            "expected_ids": ("rec_mh4_hop1", "rec_mh4_hop2"),
            "expected_graph_expanded_id": "rec_mh4_hop2",
            "records": (
                *_noise_records("mh4"),
                _bench_record(
                    "rec_mh4_hop1",
                    "etl-runner depends on warehouse-db for nightly rollups.",
                    approved_at="2031-05-10T10:00:00Z",
                    tags=("etl-runner",),
                ),
                _bench_record(
                    "rec_mh4_hop2",
                    "warehouse-db is configured as iceberg-v2.",
                    approved_at="2031-05-11T10:00:00Z",
                    tags=("warehouse-db",),
                ),
            ),
        },
        {
            "scenario_id": "multihop_replacement_chain",
            "category": "multihop_graph",
            "query": "legacy-mailer current deployment",
            "allowed_scopes": default_scopes,
            "k": 6,
            "expected_ids": ("rec_mh5_hop1", "rec_mh5_hop2"),
            "expected_graph_expanded_id": "rec_mh5_hop2",
            "records": (
                *_noise_records("mh5"),
                _bench_record(
                    "rec_mh5_hop1",
                    "legacy-mailer was replaced with ses-relay.",
                    approved_at="2031-05-10T10:00:00Z",
                    tags=("legacy-mailer",),
                ),
                _bench_record(
                    "rec_mh5_hop2",
                    "ses-relay is deployed to tokyo-prod.",
                    approved_at="2031-05-11T10:00:00Z",
                    tags=("ses-relay",),
                ),
            ),
        },
        # --- Category D: Korean / English / mixed developer dialogue replay (5) ---
        {
            "scenario_id": "ko_en_deploy_rule",
            "category": "bilingual_ko_en",
            "query": "프로덕션 배포 절차 staging-canary",
            "allowed_scopes": default_scopes,
            "k": 5,
            "expected_ids": ("rec_ko_deploy",),
            "records": (
                *_noise_records("ko1"),
                _bench_record(
                    "rec_ko_deploy",
                    "프로덕션 배포는 staging-canary 검증 후 main 브랜치에서만 실행한다.",
                    approved_at="2031-05-12T09:00:00Z",
                    tags=("배포", "staging-canary"),
                    record_type="procedure",
                ),
            ),
        },
        {
            "scenario_id": "ko_en_runtime_update",
            "category": "bilingual_ko_en",
            "query": "결제서비스 현재 런타임",
            "allowed_scopes": default_scopes,
            "k": 5,
            "expected_ids": ("rec_ko_pay_go",),
            "expected_top_id": "rec_ko_pay_go",
            "superseded_id": "rec_ko_pay_py",
            "as_of": "2031-05-15T00:00:00Z",
            "expected_as_of_ids": ("rec_ko_pay_py",),
            "forbidden_as_of_ids": ("rec_ko_pay_go",),
            "records": (
                *_noise_records("ko2"),
                _bench_record(
                    "rec_ko_pay_py",
                    "결제서비스는 python 사용.",
                    approved_at="2031-05-05T09:00:00Z",
                    tags=("결제서비스", "런타임"),
                    subject="payment-runtime",
                ),
                _bench_record(
                    "rec_ko_pay_go",
                    "결제서비스는 go 사용.",
                    approved_at="2031-06-05T09:00:00Z",
                    tags=("결제서비스", "런타임"),
                    subject="payment-runtime",
                ),
            ),
        },
        {
            "scenario_id": "ko_en_incident_cache",
            "category": "bilingual_ko_en",
            "query": "redis-cluster 메모리 초과 장애 해결",
            "allowed_scopes": default_scopes,
            "k": 5,
            "expected_ids": ("rec_ko_redis",),
            "records": (
                *_noise_records("ko3"),
                _bench_record(
                    "rec_ko_redis",
                    "redis-cluster 메모리 초과 장애는 maxmemory-policy allkeys-lru 설정으로 해결했다.",
                    approved_at="2031-05-14T11:00:00Z",
                    tags=("redis-cluster", "장애"),
                    record_type="lesson",
                ),
            ),
        },
        {
            "scenario_id": "ko_en_multihop_notif",
            "category": "bilingual_ko_en",
            "query": "알림서비스 배포 위치",
            "allowed_scopes": default_scopes,
            "k": 6,
            "expected_ids": ("rec_ko_mh1", "rec_ko_mh2"),
            "expected_graph_expanded_id": "rec_ko_mh2",
            "records": (
                *_noise_records("ko4"),
                _bench_record(
                    "rec_ko_mh1",
                    "알림서비스는 notif-queue 의존.",
                    approved_at="2031-05-10T10:00:00Z",
                    tags=("알림서비스",),
                ),
                _bench_record(
                    "rec_ko_mh2",
                    "notif-queue는 seoul-k8s 배포.",
                    approved_at="2031-05-11T10:00:00Z",
                    tags=("notif-queue",),
                ),
            ),
        },
        {
            "scenario_id": "ko_en_review_language",
            "category": "bilingual_ko_en",
            "query": "코드 리뷰 작성 언어 규칙",
            "allowed_scopes": default_scopes,
            "k": 5,
            "expected_ids": ("rec_ko_review",),
            "records": (
                *_noise_records("ko5"),
                _bench_record(
                    "rec_ko_review",
                    "코드 리뷰 코멘트는 한국어로 작성하고 에러 로그는 원문 영어로 유지한다.",
                    approved_at="2031-05-15T10:00:00Z",
                    tags=("코드리뷰", "언어"),
                    scope_kind="user-global",
                    scope_ref="default",
                ),
            ),
        },
        # --- Category E: Scope-isolation & lifecycle negative checks (4) ---
        {
            "scenario_id": "neg_foreign_project_leak",
            "category": "scope_isolation",
            "query": "secret-falcon-engine deployment config",
            "allowed_scopes": default_scopes,
            "k": 5,
            "expected_ids": (),
            "forbidden_ids": ("rec_foreign_proj",),
            "records": (
                *_noise_records("n1"),
                _bench_record(
                    "rec_foreign_proj",
                    "secret-falcon-engine is deployed to secret-zone-9.",
                    approved_at="2031-06-01T10:00:00Z",
                    tags=("secret-falcon-engine",),
                    scope_kind="project",
                    scope_ref=OTHER_PROJECT_REF,
                ),
            ),
        },
        {
            "scenario_id": "neg_foreign_thread_leak",
            "category": "scope_isolation",
            "query": "cobalt-hotfix branch rollback notes",
            "allowed_scopes": (
                {"kind": "project", "ref": ACTIVE_PROJECT_REF},
                {"kind": "thread", "ref": ACTIVE_THREAD_REF},
            ),
            "k": 5,
            "expected_ids": (),
            "forbidden_ids": ("rec_foreign_thread",),
            "records": (
                *_noise_records("n2"),
                _bench_record(
                    "rec_foreign_thread",
                    "cobalt-hotfix branch rollback notes belong strictly to foreign thread.",
                    approved_at="2031-06-01T10:00:00Z",
                    tags=("cobalt-hotfix",),
                    scope_kind="thread",
                    scope_ref=OTHER_THREAD_REF,
                ),
            ),
        },
        {
            "scenario_id": "neg_archived_excluded",
            "category": "scope_isolation",
            "query": "quartz-legacy-daemon restart steps",
            "allowed_scopes": default_scopes,
            "k": 5,
            "expected_ids": (),
            "forbidden_ids": ("rec_archived",),
            "records": (
                *_noise_records("n3"),
                _bench_record(
                    "rec_archived",
                    "quartz-legacy-daemon restart steps archived after decommission.",
                    approved_at="2031-05-01T10:00:00Z",
                    tags=("quartz-legacy-daemon",),
                    attention_tier="archive",
                ),
            ),
        },
        {
            "scenario_id": "neg_expired_excluded",
            "category": "scope_isolation",
            "query": "amber-temp-freeze window",
            "allowed_scopes": default_scopes,
            "k": 5,
            "expected_ids": (),
            "forbidden_ids": ("rec_expired",),
            "records": (
                *_noise_records("n4"),
                _bench_record(
                    "rec_expired",
                    "amber-temp-freeze window active only during May release.",
                    approved_at="2031-05-01T10:00:00Z",
                    tags=("amber-temp-freeze",),
                    retention_class="volatile",
                    expires_at="2031-05-10T00:00:00Z",
                ),
            ),
        },
    )


def _seed_store(omh_home: Path, record_specs: Sequence[Mapping[str, object]]) -> None:
    records_dir = omh_home / "memory" / "records"
    reviews_dir = omh_home / "memory" / "reviews"
    records_dir.mkdir(parents=True, exist_ok=True)
    reviews_dir.mkdir(parents=True, exist_ok=True)
    for spec in record_specs:
        record, review = materialize_fixture_record(dict(spec))
        rec_id = str(record["record_id"])
        rev_id = str(review["review_id"])
        (records_dir / f"{rec_id}.json").write_text(json.dumps(record, sort_keys=True), encoding="utf-8")
        (reviews_dir / f"{rev_id}.json").write_text(json.dumps(review, sort_keys=True), encoding="utf-8")


def _eligible_for_graph(records: Sequence[Mapping[str, Any]], now: datetime) -> list[dict[str, Any]]:
    eligible: list[dict[str, Any]] = []
    for rec in records:
        if str(rec.get("superseded_by", "") or "").strip():
            continue
        if _record_attention_tier(rec) == "archive":
            continue
        expiry_dt, expiry_status = resolve_record_expiry_deadline(rec)
        if expiry_status == DEADLINE_RESOLVED and expiry_dt is not None and expiry_dt <= now:
            continue
        eligible.append(dict(rec))
    return eligible


def _render_pack_text(record_ids: Sequence[str], records_by_id: Mapping[str, Mapping[str, Any]]) -> str:
    lines = ["<omh_memory_pack>"]
    for rid in record_ids:
        rec = records_by_id.get(rid)
        if not rec:
            continue
        rec_type = str(rec.get("record_type", "fact") or "fact")
        summary = str(rec.get("summary", "") or "")
        lines.append(f'  <record id="{rid}" type="{rec_type}">{summary}</record>')
    lines.append("</omh_memory_pack>")
    return "\n".join(lines)


def _percentile(samples: Sequence[float], pct: float) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    if len(ordered) == 1:
        return round(ordered[0], 4)
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return round(ordered[low], 4)
    weight = rank - low
    return round(ordered[low] * (1.0 - weight) + ordered[high] * weight, 4)


def _run_scenario(scenario: Mapping[str, Any], *, now: datetime) -> dict[str, Any]:
    scenario_id = str(scenario["scenario_id"])
    category = str(scenario["category"])
    query = str(scenario["query"])
    allowed_scopes = [dict(s) for s in scenario["allowed_scopes"]]
    scope_keys = [sk for sk in (scope_key_for_scope(s) for s in allowed_scopes) if sk]
    k = int(scenario.get("k", 6))
    expected_ids = tuple(str(x) for x in scenario.get("expected_ids", ()))
    forbidden_ids = tuple(str(x) for x in scenario.get("forbidden_ids", ()))
    expected_top_id = str(scenario.get("expected_top_id", "") or "")
    superseded_id = str(scenario.get("superseded_id", "") or "")
    expected_graph_expanded_id = str(scenario.get("expected_graph_expanded_id", "") or "")
    as_of = scenario.get("as_of")
    expected_as_of_ids = tuple(str(x) for x in scenario.get("expected_as_of_ids", ()))
    forbidden_as_of_ids = tuple(str(x) for x in scenario.get("forbidden_as_of_ids", ()))

    with TemporaryDirectory(prefix=f"omh-bench-{scenario_id}-") as tmp:
        omh_home = Path(tmp) / ".omh"
        memory_dir = omh_home / "memory"
        _seed_store(omh_home, scenario["records"])
        snapshot = read_record_store_snapshot((omh_home,))
        eligible = _eligible_for_graph(snapshot.records, now)
        eligible_by_id = {str(rec["record_id"]): rec for rec in eligible}
        sync_records_to_graph(memory_dir, eligible, rebuild=True, recorded_at=now)

        # Timed recall + 1-hop read-only graph expansion.
        t0 = time.perf_counter()
        selection = select_memory_recall(
            list(snapshot.records),
            query,
            allowed_scopes=allowed_scopes,
            required_scope_kinds=("project",),
            inspection=False,
            review_resolver=snapshot.reviews,
            operation_states=snapshot.operation_states,
            usage=snapshot.usage,
            pins=set(snapshot.pins),
            executor_target="hermes",
            limit=k,
            now=now,
            query_fallback=False,
        )
        graph_res = query_entity_neighbors(
            memory_dir,
            query,
            scope_keys,
            active_only=True,
            no_disk_writes=True,
            max_records=k,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        lexical_ids = [
            str(item.get("record_id", ""))
            for item in selection.pack.get("included_records", [])
            if isinstance(item, Mapping) and item.get("record_id")
        ]
        # Combine lexical + scope-checked eligible 1-hop graph records.
        combined_ids: list[str] = list(lexical_ids)
        for rid in graph_res["record_ids"]:
            if rid in combined_ids:
                continue
            rec = eligible_by_id.get(rid)
            if rec is None or scope_key_for_record(rec) not in scope_keys:
                continue
            if len(combined_ids) < k:
                combined_ids.append(rid)

        pack_text = _render_pack_text(combined_ids, eligible_by_id)
        pack_chars = len(pack_text)
        estimated_tokens = round(pack_chars / 4.0, 2)

        # Optional historical as_of check.
        as_of_passed: bool | None = None
        as_of_record_ids: list[str] = []
        if as_of is not None:
            hist_res = query_entity_neighbors(
                memory_dir,
                query,
                scope_keys,
                as_of=str(as_of),
                no_disk_writes=True,
                max_records=k,
            )
            as_of_record_ids = list(hist_res["record_ids"])
            as_of_passed = all(eid in as_of_record_ids for eid in expected_as_of_ids) and all(
                fid not in as_of_record_ids for fid in forbidden_as_of_ids
            )

    # Compute accuracy metrics for this scenario.
    recall_at_k: float | None = None
    mrr: float | None = None
    if expected_ids:
        hits = sum(1 for eid in expected_ids if eid in combined_ids[:k])
        recall_at_k = hits / len(expected_ids)
        first_rank = next(
            (idx for idx, rid in enumerate(combined_ids[:k], start=1) if rid in expected_ids),
            None,
        )
        mrr = (1.0 / first_rank) if first_rank is not None else 0.0

    forbidden_leaked = [
        fid for fid in forbidden_ids if fid in combined_ids or fid in graph_res["record_ids"]
    ]
    temporal_order_ok = True
    if expected_top_id:
        if not combined_ids or combined_ids[0] != expected_top_id:
            temporal_order_ok = False
        if superseded_id and superseded_id in combined_ids:
            if combined_ids.index(expected_top_id) >= combined_ids.index(superseded_id):
                temporal_order_ok = False

    multihop_ok = True
    if expected_graph_expanded_id:
        multihop_ok = (
            expected_graph_expanded_id in graph_res["expanded_record_ids"]
            and expected_graph_expanded_id in combined_ids[:k]
        )

    passed = (
        (recall_at_k is None or recall_at_k == 1.0)
        and not forbidden_leaked
        and temporal_order_ok
        and multihop_ok
        and (as_of_passed is None or as_of_passed)
    )
    return {
        "scenario_id": scenario_id,
        "category": category,
        "passed": passed,
        "recall_at_k": round(recall_at_k, 4) if recall_at_k is not None else None,
        "mrr": round(mrr, 4) if mrr is not None else None,
        "temporal_order_ok": temporal_order_ok,
        "as_of_passed": as_of_passed,
        "multihop_ok": multihop_ok,
        "forbidden_leaked": forbidden_leaked,
        "lexical_ids": lexical_ids,
        "graph_expanded_ids": list(graph_res["expanded_record_ids"]),
        "recalled_ids": combined_ids,
        "as_of_record_ids": as_of_record_ids,
        "latency_ms": round(elapsed_ms, 4),
        "pack_chars": pack_chars,
        "estimated_tokens": estimated_tokens,
    }


def _format_utc_clock(moment: datetime) -> str:
    dt = moment.astimezone(timezone.utc) if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def run_multisession_benchmark(
    *,
    scenarios: Sequence[Mapping[str, Any]] | None = None,
    now: datetime = BENCHMARK_CLOCK,
) -> dict[str, Any]:
    """Run the 3-axis multi-session memory benchmark and return structured metrics."""
    suite = tuple(scenarios) if scenarios is not None else build_default_multisession_scenarios()
    results = [_run_scenario(case, now=now) for case in suite]

    positive_recalls = [float(r["recall_at_k"]) for r in results if r["recall_at_k"] is not None]
    positive_mrrs = [float(r["mrr"]) for r in results if r["mrr"] is not None]
    as_of_checks = [bool(r["as_of_passed"]) for r in results if r["as_of_passed"] is not None]

    def _category_rate(cat: str) -> float:
        cat_rows = [r for r in results if r["category"] == cat]
        if not cat_rows:
            return 1.0
        return round(sum(1 for r in cat_rows if r["passed"]) / len(cat_rows), 4)

    passed_count = sum(1 for r in results if r["passed"])
    failed_count = len(results) - passed_count
    overall_pass_rate = round(passed_count / len(results), 4) if results else 1.0

    latencies = [float(r["latency_ms"]) for r in results]
    chars_list = [int(r["pack_chars"]) for r in results]
    total_chars = sum(chars_list)
    avg_chars = round(total_chars / len(chars_list), 2) if chars_list else 0.0
    total_tokens = round(total_chars / 4.0, 2)
    avg_tokens = round(avg_chars / 4.0, 2)
    max_tokens = round((max(chars_list) if chars_list else 0) / 4.0, 2)

    return {
        "schema_version": BENCHMARK_SCHEMA_VERSION,
        "corpus_version": BENCHMARK_CORPUS_VERSION,
        "clock": _format_utc_clock(now),
        "scenario_count": len(results),
        "passed": failed_count == 0,
        "accuracy": {
            "recall_at_k": round(sum(positive_recalls) / len(positive_recalls), 4) if positive_recalls else 1.0,
            "mrr": round(sum(positive_mrrs) / len(positive_mrrs), 4) if positive_mrrs else 1.0,
            "multi_session_fact_accuracy": _category_rate("multi_session_fact"),
            "temporal_update_accuracy": _category_rate("temporal_state_update"),
            "temporal_as_of_accuracy": (
                round(sum(1 for ok in as_of_checks if ok) / len(as_of_checks), 4) if as_of_checks else 1.0
            ),
            "multihop_graph_accuracy": _category_rate("multihop_graph"),
            "bilingual_ko_en_accuracy": _category_rate("bilingual_ko_en"),
            "scope_isolation_pass_rate": _category_rate("scope_isolation"),
            "overall_pass_rate": overall_pass_rate,
            "passed_scenarios": passed_count,
            "failed_scenarios": failed_count,
        },
        "latency_ms": {
            "p50": _percentile(latencies, 50.0),
            "p95": _percentile(latencies, 95.0),
            "mean": round(sum(latencies) / len(latencies), 4) if latencies else 0.0,
            "max": round(max(latencies), 4) if latencies else 0.0,
            "samples_count": len(latencies),
        },
        "token_cost": {
            "formula": "chars / 4",
            "total_chars": total_chars,
            "avg_chars_per_pack": avg_chars,
            "total_estimated_tokens": total_tokens,
            "avg_estimated_tokens_per_pack": avg_tokens,
            "max_estimated_tokens_per_pack": max_tokens,
        },
        "scenarios": results,
        "claim_boundary": (
            "Offline OMH-owned multi-session benchmark evidence only: measures local recall selector "
            "plus bitemporal entity-graph expansion across accuracy, latency, and estimated token "
            "cost with zero LLM or network calls. Not an external vendor or model-judge benchmark."
        ),
    }
