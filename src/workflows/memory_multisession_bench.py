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

from collections.abc import Iterator, Mapping, Sequence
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


def build_default_multisession_scenarios() -> tuple[dict[str, Any], ...]:
    """Return >= 20 deterministic multi-session developer memory scenarios."""
    distractors = (
        _bench_record(
            "_noise_1",
            "Design team uses Figma for quarterly icon refreshes.",
            approved_at="2031-05-01T09:00:00Z",
            tags=("design", "icons"),
        ),
        _bench_record(
            "_noise_2",
            "Marketing handbook lives in docs/brand-voice.md.",
            approved_at="2031-05-03T10:00:00Z",
            tags=("docs", "marketing"),
        ),
        _bench_record(
            "_noise_3",
            "Weekly retrospective runs every Thursday at 16:00 KST.",
            approved_at="2031-05-05T11:00:00Z",
            tags=("ceremony", "retro"),
        ),
    )

    def noise_records(prefix: str) -> Iterator[dict[str, object]]:
        # The tags list is the only mutable field in a record. Keep every
        # scenario independent, even when a caller edits its sample records.
        for item in distractors:
            tags = item["tags"]
            assert isinstance(tags, list)
            yield {**item, "record_id": prefix + str(item["record_id"]), "tags": tags.copy()}

    default_scopes = (
        {"kind": "project", "ref": ACTIVE_PROJECT_REF},
        {"kind": "user-global", "ref": "default"},
    )

    def scenario(
        scenario_id: str, category: str, query: str, noise: str,
        expected: tuple[str, ...], *records: dict[str, object],
        scopes=default_scopes, k: int = 5, **checks: object,
    ) -> dict[str, Any]:
        return {
            "scenario_id": scenario_id,
            "category": category,
            "query": query,
            "allowed_scopes": scopes,
            "k": k,
            "expected_ids": expected,
            **checks,
            "records": (*noise_records(noise), *records),
        }

    def update(
        scenario_id: str, category: str, query: str, noise: str, *,
        subject: str, tags: tuple[str, ...], as_of: str,
        previous: tuple[str, str, str], current: tuple[str, str, str],
    ) -> dict[str, Any]:
        old_id, old_time, old_text = previous
        new_id, new_time, new_text = current
        return scenario(
            scenario_id, category, query, noise, (new_id,),
            _bench_record(old_id, old_text, approved_at=old_time, tags=tags, subject=subject),
            _bench_record(new_id, new_text, approved_at=new_time, tags=tags, subject=subject),
            expected_top_id=new_id, superseded_id=old_id, as_of=as_of,
            expected_as_of_ids=(old_id,), forbidden_as_of_ids=(new_id,),
        )

    def multihop(
        scenario_id: str, category: str, query: str, noise: str, *,
        first: tuple[str, str, str], second: tuple[str, str, str],
    ) -> dict[str, Any]:
        first_id, origin, first_text = first
        second_id, bridge, second_text = second
        return scenario(
            scenario_id, category, query, noise, (first_id, second_id),
            _bench_record(first_id, first_text, tags=(origin,), approved_at="2031-05-10T10:00:00Z"),
            _bench_record(second_id, second_text, tags=(bridge,), approved_at="2031-05-11T10:00:00Z"),
            k=6, expected_graph_expanded_id=second_id,
        )

    return (
        # --- Category A: Multi-session fact & preference retrieval (5) ---
        scenario(
            "ms_pref_editor", "multi_session_fact",
            "Which editor and formatter setup does the user prefer?", "s1", ("rec_pref_editor",),
            _bench_record(
                "rec_pref_editor", "User prefers Neovim with ruff formatter for Python repositories.",
                approved_at="2031-05-02T08:00:00Z", tags=("editor", "formatter", "preference"),
                scope_kind="user-global", scope_ref="default",
            ),
        ),
        scenario(
            "ms_arch_pgvector", "multi_session_fact",
            "What vector index storage did we choose for embeddings?", "s2", ("rec_arch_pgvector",),
            _bench_record(
                "rec_arch_pgvector", "search-service decided to use pgvector on PostgreSQL for embeddings storage.",
                approved_at="2031-05-06T12:00:00Z", tags=("architecture", "embeddings", "pgvector"),
                record_type="decision",
            ),
        ),
        scenario(
            "ms_incident_redis_pool", "multi_session_fact",
            "How did we fix the Redis connection pool exhaustion incident?", "s3", ("rec_inc_redis",),
            _bench_record(
                "rec_inc_redis",
                "Redis connection pool exhaustion under traffic spikes is fixed by capping max_connections=64 and enabling socket_keepalive.",
                approved_at="2031-05-08T14:30:00Z", tags=("incident", "redis", "pool"),
                record_type="lesson",
            ),
        ),
        scenario(
            "ms_deploy_canary", "multi_session_fact",
            "What is our staging canary rollout procedure before production deploy?", "s4", ("rec_proc_canary",),
            _bench_record(
                "rec_proc_canary",
                "Before production deploy, run staging canary rollout at 10 percent traffic for 15 minutes and check p99 error budget.",
                approved_at="2031-05-09T15:00:00Z", tags=("deploy", "canary", "staging"),
                record_type="procedure",
            ),
        ),
        scenario(
            "ms_service_ownership", "multi_session_fact",
            "Who owns ledger-service?", "s5", ("rec_owner_ledger",),
            _bench_record(
                "rec_owner_ledger", "ledger-service is owned by FinOpsTeam and requires two reviewers on schema changes.",
                approved_at="2031-05-10T09:00:00Z", tags=("ownership", "ledger-service"),
            ),
        ),
        # --- Category B: Temporal state-update accuracy + as_of historical recovery (5) ---
        update(
            "temporal_runtime_update", "temporal_state_update",
            "What runtime does billing-service use right now?", "t1",
            subject="billing-runtime", tags=("billing-service", "runtime"), as_of="2031-05-15T00:00:00Z",
            previous=("rec_billing_py", "2031-05-01T10:00:00Z", "billing-service uses python for invoice calculation."),
            current=("rec_billing_go", "2031-06-01T10:00:00Z", "billing-service uses go for invoice calculation."),
        ),
        update(
            "temporal_db_migration", "temporal_state_update",
            "What database does orders-api use currently?", "t2",
            subject="orders-db", tags=("orders-api", "database"), as_of="2031-05-12T00:00:00Z",
            previous=("rec_orders_mysql", "2031-05-02T10:00:00Z", "orders-api uses mysql as primary datastore."),
            current=("rec_orders_pg", "2031-06-02T10:00:00Z", "orders-api uses postgres as primary datastore."),
        ),
        update(
            "temporal_deploy_region", "temporal_state_update",
            "Where is search-worker deployed right now?", "t3",
            subject="search-worker-region", tags=("search-worker", "region"), as_of="2031-05-14T00:00:00Z",
            previous=("rec_worker_us", "2031-05-03T10:00:00Z", "search-worker is deployed to us-east-1."),
            current=("rec_worker_seoul", "2031-06-03T10:00:00Z", "search-worker is deployed to ap-northeast-2."),
        ),
        update(
            "temporal_owner_handoff", "temporal_state_update",
            "Who owns auth-gateway right now?", "t4",
            subject="auth-gateway-owner", tags=("auth-gateway", "owner"), as_of="2031-05-16T00:00:00Z",
            previous=("rec_auth_alice", "2031-05-04T10:00:00Z", "auth-gateway is owned by Alice."),
            current=("rec_auth_bob", "2031-06-04T10:00:00Z", "auth-gateway is owned by Bob."),
        ),
        update(
            "temporal_config_switch", "temporal_state_update",
            "What is release-branch configured as recently?", "t5",
            subject="release-branch", tags=("release-branch", "git"), as_of="2031-05-18T00:00:00Z",
            previous=("rec_branch_dev", "2031-05-05T10:00:00Z", "release-branch is configured as develop."),
            current=("rec_branch_main", "2031-06-05T10:00:00Z", "release-branch is configured as main."),
        ),
        # --- Category C: 1-hop entity-graph multi-hop retrieval (5) ---
        multihop(
            "multihop_service_to_region", "multihop_graph",
            "checkout-api infrastructure details", "mh1",
            first=("rec_mh1_hop1", "checkout-api", "checkout-api depends on redis-primary for cart locks."),
            second=("rec_mh1_hop2", "redis-primary", "redis-primary is deployed to seoul-az1."),
        ),
        multihop(
            "multihop_worker_to_owner", "multihop_graph",
            "invoice-worker upstream contact", "mh2",
            first=("rec_mh2_hop1", "invoice-worker", "invoice-worker depends on kafka-bus for settlement events."),
            second=("rec_mh2_hop2", "kafka-bus", "kafka-bus is owned by PlatformTeam."),
        ),
        multihop(
            "multihop_console_to_crypto", "multihop_graph",
            "web-console signing algorithm", "mh3",
            first=("rec_mh3_hop1", "web-console", "web-console depends on token-broker for session login."),
            second=("rec_mh3_hop2", "token-broker", "token-broker uses ed25519 keys."),
        ),
        multihop(
            "multihop_etl_to_format", "multihop_graph",
            "etl-runner table format", "mh4",
            first=("rec_mh4_hop1", "etl-runner", "etl-runner depends on warehouse-db for nightly rollups."),
            second=("rec_mh4_hop2", "warehouse-db", "warehouse-db is configured as iceberg-v2."),
        ),
        multihop(
            "multihop_replacement_chain", "multihop_graph",
            "legacy-mailer current deployment", "mh5",
            first=("rec_mh5_hop1", "legacy-mailer", "legacy-mailer was replaced with ses-relay."),
            second=("rec_mh5_hop2", "ses-relay", "ses-relay is deployed to tokyo-prod."),
        ),
        # --- Category D: Korean / English / mixed developer dialogue replay (5) ---
        scenario(
            "ko_en_deploy_rule", "bilingual_ko_en",
            "프로덕션 배포 절차 staging-canary", "ko1", ("rec_ko_deploy",),
            _bench_record(
                "rec_ko_deploy", "프로덕션 배포는 staging-canary 검증 후 main 브랜치에서만 실행한다.",
                approved_at="2031-05-12T09:00:00Z", tags=("배포", "staging-canary"),
                record_type="procedure",
            ),
        ),
        update(
            "ko_en_runtime_update", "bilingual_ko_en",
            "결제서비스 현재 런타임", "ko2",
            subject="payment-runtime", tags=("결제서비스", "런타임"), as_of="2031-05-15T00:00:00Z",
            previous=("rec_ko_pay_py", "2031-05-05T09:00:00Z", "결제서비스는 python 사용."),
            current=("rec_ko_pay_go", "2031-06-05T09:00:00Z", "결제서비스는 go 사용."),
        ),
        scenario(
            "ko_en_incident_cache", "bilingual_ko_en",
            "redis-cluster 메모리 초과 장애 해결", "ko3", ("rec_ko_redis",),
            _bench_record(
                "rec_ko_redis", "redis-cluster 메모리 초과 장애는 maxmemory-policy allkeys-lru 설정으로 해결했다.",
                approved_at="2031-05-14T11:00:00Z", tags=("redis-cluster", "장애"),
                record_type="lesson",
            ),
        ),
        multihop(
            "ko_en_multihop_notif", "bilingual_ko_en",
            "알림서비스 배포 위치", "ko4",
            first=("rec_ko_mh1", "알림서비스", "알림서비스는 notif-queue 의존."),
            second=("rec_ko_mh2", "notif-queue", "notif-queue는 seoul-k8s 배포."),
        ),
        scenario(
            "ko_en_review_language", "bilingual_ko_en",
            "코드 리뷰 작성 언어 규칙", "ko5", ("rec_ko_review",),
            _bench_record(
                "rec_ko_review", "코드 리뷰 코멘트는 한국어로 작성하고 에러 로그는 원문 영어로 유지한다.",
                approved_at="2031-05-15T10:00:00Z", tags=("코드리뷰", "언어"),
                scope_kind="user-global", scope_ref="default",
            ),
        ),
        # --- Category E: Scope-isolation & lifecycle negative checks (4) ---
        scenario(
            "neg_foreign_project_leak", "scope_isolation",
            "secret-falcon-engine deployment config", "n1", (),
            _bench_record(
                "rec_foreign_proj", "secret-falcon-engine is deployed to secret-zone-9.",
                approved_at="2031-06-01T10:00:00Z", tags=("secret-falcon-engine",),
                scope_kind="project", scope_ref=OTHER_PROJECT_REF,
            ),
            forbidden_ids=("rec_foreign_proj",),
        ),
        scenario(
            "neg_foreign_thread_leak", "scope_isolation",
            "cobalt-hotfix branch rollback notes", "n2", (),
            _bench_record(
                "rec_foreign_thread", "cobalt-hotfix branch rollback notes belong strictly to foreign thread.",
                approved_at="2031-06-01T10:00:00Z", tags=("cobalt-hotfix",),
                scope_kind="thread", scope_ref=OTHER_THREAD_REF,
            ),
            scopes=(
                {"kind": "project", "ref": ACTIVE_PROJECT_REF},
                {"kind": "thread", "ref": ACTIVE_THREAD_REF},
            ),
            forbidden_ids=("rec_foreign_thread",),
        ),
        scenario(
            "neg_archived_excluded", "scope_isolation",
            "quartz-legacy-daemon restart steps", "n3", (),
            _bench_record(
                "rec_archived", "quartz-legacy-daemon restart steps archived after decommission.",
                approved_at="2031-05-01T10:00:00Z", tags=("quartz-legacy-daemon",),
                attention_tier="archive",
            ),
            forbidden_ids=("rec_archived",),
        ),
        scenario(
            "neg_expired_excluded", "scope_isolation",
            "amber-temp-freeze window", "n4", (),
            _bench_record(
                "rec_expired", "amber-temp-freeze window active only during May release.",
                approved_at="2031-05-01T10:00:00Z", tags=("amber-temp-freeze",),
                retention_class="volatile", expires_at="2031-05-10T00:00:00Z",
            ),
            forbidden_ids=("rec_expired",),
        ),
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
