"""Offline, deterministic background reflection and consolidation pass for OMH memory.

Runs strictly offline with zero LLM or network calls:
1. Resolves an explicit, fail-closed scope allowlist (never wildcards across all
   projects/channels when ``repo_root`` and ``scope_keys`` are omitted: defaults
   strictly to ``("user-global:default",)``).
2. Enforces principal isolation (``principal_recall_decision(..., None, shared_surface=False)``)
   and canonical review/replay/operation eligibility (``evaluate_memory_replay`` +
   immutable ``reviews`` + completed ``operation_states``).
3. Refreshes (or previews in dry-run) ONLY the resolved ``scope_keys`` in the
   bitemporal entity graph (``graph.sqlite``), never wiping other scopes.
4. Detects intra-scope duplicate / near-duplicate clusters (token Jaccard >= 0.65)
   with full-text credential screening before token extraction.
5. Detects intra-scope contradiction and state-transition candidates (graph relation
   transitions and same-subject conflicts).
6. Synthesizes structured reflection insights (``reflect_summary``): recurring topics,
   active entity state table, stale/expiring cleanup plan, and promotion/demotion
   recommendations.
7. Writes a compact ``reflect_report/v1`` artifact under
   ``<memory_root>/profiles/<slot>/reflect.json`` only when ``dry_run=False``, using
   ``guard_store_write`` + ``atomic_write_json``.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta, timezone
import hashlib
from pathlib import Path
import re
from typing import Any

from ..paths import OmhPaths
from ..plugin_bundle.omh.iso_datetime import strict_fromisoformat
from ..plugin_bundle.omh.memory_dreaming import (
    REFLECT_REPORT_SCHEMA_VERSION,
    read_dreaming_mode_setting,
    recall_candidate_rows,
    reflect_report_path,
)
from ..plugin_bundle.omh.memory_governance import (
    DEADLINE_RESOLVED,
    PRINCIPAL_PROJECT_MEMORY_RECORD_SCHEMA_VERSION,
    PROJECT_MEMORY_RECORD_SCHEMA_VERSION,
    contains_credential_like_material,
    resolve_record_expiry_deadline,
)
from ..plugin_bundle.omh.memory_graph import (
    build_in_memory_graph_snapshot,
    extract_entities_from_text,
    is_credential_like_token,
    normalize_entity_name,
    scope_key_for_record,
    sync_records_to_graph,
)
from ..plugin_bundle.omh.memory_principals import principal_recall_decision
from ..plugin_bundle.omh.memory_recall_selector import _evaluate_memory_artifact
from ..plugin_bundle.omh.memory_recall_support import (
    _EXPIRES_SOON_DAYS,
    _record_attention_tier,
    normalized_summary_key,
    record_subject,
)
from ..plugin_bundle.omh.memory_records import read_record_store_snapshot, read_served_counts
from ..plugin_bundle.omh.memory_store_io import atomic_write_json, guard_store_write
from ..plugin_bundle.omh.project_identity import resolve_project_identity

DEFAULT_DUPLICATE_JACCARD_THRESHOLD = 0.65
DEFAULT_REFLECT_SCOPE_KEYS = ("user-global:default",)
_TOKEN_RE = re.compile(r"[A-Za-z0-9가-힣\u4e00-\u9fff][A-Za-z0-9가-힣\u4e00-\u9fff_.:/\-]*")
_REFLECT_STOPWORDS = frozenset(
    {
        "a", "an", "the", "and", "or", "for", "with", "from", "into", "to", "of",
        "in", "on", "at", "by", "as", "is", "are", "was", "were", "be", "been",
        "that", "this", "it", "we", "our", "not", "no", "but", "so", "if",
    }
)
_EXPIRED_REASONS = frozenset({"expired_standard", "expired_volatile", "expired_durable", "unresolved_expired"})


def _utc_now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    return now.astimezone(timezone.utc) if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)


def _iso_utc(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso(raw: object) -> datetime | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        dt = strict_fromisoformat(text)
    except ValueError:
        return None
    return dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _summary_tokens(summary: str) -> frozenset[str]:
    text = str(summary or "")
    if contains_credential_like_material(text):
        return frozenset()
    tokens: set[str] = set()
    for raw in _TOKEN_RE.findall(text):
        cleaned = raw.strip(".,;:!?`'\"()[]{}").lower()
        if not cleaned or len(cleaned) < 2 or cleaned in _REFLECT_STOPWORDS:
            continue
        if is_credential_like_token(cleaned):
            continue
        norm = normalize_entity_name(cleaned)
        tokens.add(norm or cleaned)
    return frozenset(tokens)


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    union_len = len(a | b)
    if union_len == 0:
        return 0.0
    return len(a & b) / union_len


def _record_sort_key(record: Mapping[str, Any]) -> tuple[str, str]:
    admission = record.get("admission") if isinstance(record.get("admission"), Mapping) else {}
    stamp = str(
        record.get("approved_at")
        or admission.get("admitted_at")
        or record.get("updated_at")
        or record.get("created_at")
        or ""
    )
    return (stamp, str(record.get("record_id", "") or ""))


def _detect_duplicate_clusters(
    records: list[dict[str, Any]],
    *,
    threshold: float,
) -> list[dict[str, Any]]:
    by_scope: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        scope_key = scope_key_for_record(record)
        if scope_key:
            by_scope[scope_key].append(record)

    clusters: list[dict[str, Any]] = []
    for scope_key in sorted(by_scope):
        scoped = sorted(by_scope[scope_key], key=_record_sort_key)
        tokens_by_id = {
            str(rec.get("record_id", "")): _summary_tokens(str(rec.get("summary", "") or ""))
            for rec in scoped
        }
        adjacency: dict[str, set[str]] = defaultdict(set)
        pair_scores: dict[tuple[str, str], float] = {}
        for idx, left in enumerate(scoped):
            left_id = str(left.get("record_id", ""))
            left_tokens = tokens_by_id[left_id]
            for right in scoped[idx + 1 :]:
                right_id = str(right.get("record_id", ""))
                score = _jaccard(left_tokens, tokens_by_id[right_id])
                if score >= threshold:
                    adjacency[left_id].add(right_id)
                    adjacency[right_id].add(left_id)
                    pair_scores[(min(left_id, right_id), max(left_id, right_id))] = score

        records_by_id = {str(rec.get("record_id", "")): rec for rec in scoped}
        visited: set[str] = set()
        for rec in scoped:
            start_id = str(rec.get("record_id", ""))
            if start_id in visited or start_id not in adjacency:
                continue
            component: list[str] = []
            stack = [start_id]
            visited.add(start_id)
            while stack:
                node = stack.pop()
                component.append(node)
                for neighbor in sorted(adjacency[node]):
                    if neighbor not in visited:
                        visited.add(neighbor)
                        stack.append(neighbor)
            if len(component) < 2:
                continue
            component.sort(key=lambda rid: _record_sort_key(records_by_id[rid]))
            keep_id = component[-1]
            retire_ids = [rid for rid in component if rid != keep_id]
            scores = [
                pair_scores[(min(a, b), max(a, b))]
                for i, a in enumerate(component)
                for b in component[i + 1 :]
                if (min(a, b), max(a, b)) in pair_scores
            ]
            shared = sorted(set.intersection(*(set(tokens_by_id[rid]) for rid in component)))[:10]
            cluster_digest = hashlib.sha256(
                f"{scope_key}\0{','.join(sorted(component))}".encode("utf-8")
            ).hexdigest()[:12]
            clusters.append(
                {
                    "cluster_id": f"dup_{cluster_digest}",
                    "scope_key": scope_key,
                    "record_ids": component,
                    "max_jaccard": round(max(scores) if scores else threshold, 4),
                    "recommended_keep": keep_id,
                    "recommended_retire": retire_ids,
                    "shared_tokens": shared,
                }
            )
    return clusters


def _detect_contradiction_candidates(
    records: list[dict[str, Any]],
    graph_snapshot: Mapping[str, Any],
) -> list[dict[str, Any]]:
    records_by_id = {str(rec.get("record_id", "")): rec for rec in records}
    candidates: list[dict[str, Any]] = []
    seen_record_pairs: set[tuple[str, str, tuple[str, ...]]] = set()

    # 1. Graph relation transitions: same (scope_key, src_entity, relation) with distinct dst_entity.
    edges = graph_snapshot.get("edges")
    edge_list = edges if isinstance(edges, list) else []
    grouped_edges: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for edge in edge_list:
        if not isinstance(edge, Mapping):
            continue
        key = (
            str(edge.get("scope_key", "")),
            str(edge.get("src_name", "")),
            str(edge.get("relation", "")),
        )
        if all(key):
            grouped_edges[key].append(dict(edge))

    for (scope_key, src_name, relation), group in sorted(grouped_edges.items()):
        ordered = sorted(group, key=lambda e: (str(e.get("valid_from", "")), str(e.get("record_id", ""))))
        distinct_values: list[str] = []
        record_ids: list[str] = []
        for edge in ordered:
            dst = str(edge.get("dst_name", ""))
            rid = str(edge.get("record_id", ""))
            if dst and dst not in distinct_values:
                distinct_values.append(dst)
            if rid and rid not in record_ids:
                record_ids.append(rid)
        if len(distinct_values) >= 2 and len(record_ids) >= 2:
            active_id = str(ordered[-1].get("record_id", ""))
            supersede_ids = [rid for rid in record_ids if rid != active_id]
            dedup_key = ("relation_transition", scope_key, tuple(sorted(record_ids)))
            if dedup_key not in seen_record_pairs:
                seen_record_pairs.add(dedup_key)
                candidates.append(
                    {
                        "kind": "relation_transition",
                        "scope_key": scope_key,
                        "src_entity": src_name,
                        "relation": relation,
                        "values": distinct_values,
                        "record_ids": record_ids,
                        "recommended_active": active_id,
                        "recommended_supersede": supersede_ids,
                    }
                )

    # 2. Declared subject conflicts: same (scope_key, subject) across active records with differing summaries.
    by_subject: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        subject = record_subject(record)
        scope_key = scope_key_for_record(record)
        if subject and scope_key:
            by_subject[(scope_key, subject)].append(record)

    for (scope_key, subject), group in sorted(by_subject.items()):
        if len(group) < 2:
            continue
        ordered = sorted(group, key=_record_sort_key)
        summary_keys = {normalized_summary_key(str(rec.get("summary", "") or "")) for rec in ordered}
        if len(summary_keys) < 2:
            continue
        record_ids = [str(rec.get("record_id", "")) for rec in ordered]
        active_id = record_ids[-1]
        supersede_ids = [rid for rid in record_ids if rid != active_id]
        dedup_key = ("subject_conflict", scope_key, tuple(sorted(record_ids)))
        if dedup_key not in seen_record_pairs:
            seen_record_pairs.add(dedup_key)
            candidates.append(
                {
                    "kind": "subject_conflict",
                    "scope_key": scope_key,
                    "subject": subject,
                    "record_ids": record_ids,
                    "recommended_active": active_id,
                    "recommended_supersede": supersede_ids,
                    "latest_approved_at": str(records_by_id[active_id].get("approved_at", "") or ""),
                }
            )
    return candidates


def _has_valid_review_and_operation(
    record: Mapping[str, Any],
    *,
    reviews: Mapping[str, Mapping[str, object]],
    operation_states: Mapping[str, str],
) -> bool:
    schema_version = str(record.get("schema_version", "") or "")
    if schema_version not in (PROJECT_MEMORY_RECORD_SCHEMA_VERSION, PRINCIPAL_PROJECT_MEMORY_RECORD_SCHEMA_VERSION):
        return False
    admission = record.get("admission")
    review_id = admission.get("review_id") if isinstance(admission, Mapping) else ""
    if not isinstance(review_id, str) or not review_id or review_id not in reviews:
        return False
    operation_id = record.get("operation_id")
    if isinstance(operation_id, str) and operation_id:
        if operation_states.get(operation_id) != "completed":
            return False
    return True


def _classify_cleanup_and_active(
    records: list[dict[str, Any]],
    *,
    reviews: dict[str, dict[str, object]],
    operation_states: dict[str, str],
    now: datetime,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """Filter records by principal isolation and canonical replay/review/operation eligibility."""
    eligible_active: list[dict[str, Any]] = []
    cleanup_plan: list[dict[str, Any]] = []
    excluded_count = 0
    soon_cutoff = now + timedelta(days=_EXPIRES_SOON_DAYS)

    for record in records:
        record_id = str(record.get("record_id", "") or "")
        if not record_id:
            excluded_count += 1
            continue

        # Principal isolation: never admit principal-bound v3 records into shared graph/reflect.
        identity_decision = principal_recall_decision(record, None, shared_surface=False)
        if not bool(identity_decision.get("allowed")):
            excluded_count += 1
            continue

        if str(record.get("superseded_by", "") or "").strip():
            excluded_count += 1
            continue
        if _record_attention_tier(record) == "archive":
            excluded_count += 1
            continue

        # Canonical immutable review & operation-completion gate.
        if not _has_valid_review_and_operation(record, reviews=reviews, operation_states=operation_states):
            excluded_count += 1
            continue

        scope_dict = record.get("scope") if isinstance(record.get("scope"), dict) else None
        replay = _evaluate_memory_artifact(
            record,
            operation_states=operation_states,
            now=now,
            requested_scope=scope_dict,
            review_resolver=reviews,
        )
        scope_key = scope_key_for_record(record)
        reason_code = str(replay.get("reason_code", "") or "")

        if not bool(replay.get("eligible")):
            if reason_code in _EXPIRED_REASONS:
                expiry_dt, expiry_status = resolve_record_expiry_deadline(record)
                deadline_str = _iso_utc(expiry_dt) if (expiry_status == DEADLINE_RESOLVED and expiry_dt is not None) else ""
                cleanup_plan.append(
                    {
                        "record_id": record_id,
                        "scope_key": scope_key,
                        "status": "expired",
                        "deadline": deadline_str,
                        "recommended_action": "retire",
                    }
                )
            elif reason_code == "stale_review_required":
                revalidation = record.get("revalidation") if isinstance(record.get("revalidation"), Mapping) else {}
                staleness = record.get("staleness") if isinstance(record.get("staleness"), Mapping) else {}
                review_due = _parse_iso(
                    revalidation.get("deadline") or staleness.get("review_due_at") or staleness.get("stale_after")
                )
                cleanup_plan.append(
                    {
                        "record_id": record_id,
                        "scope_key": scope_key,
                        "status": "stale_review_due",
                        "deadline": _iso_utc(review_due) if review_due is not None else "",
                        "recommended_action": "confirm",
                    }
                )
            else:
                excluded_count += 1
            continue

        # Eligible active record: also note approaching expiry within window.
        expiry_dt, expiry_status = resolve_record_expiry_deadline(record)
        if expiry_status == DEADLINE_RESOLVED and expiry_dt is not None and expiry_dt <= soon_cutoff:
            cleanup_plan.append(
                {
                    "record_id": record_id,
                    "scope_key": scope_key,
                    "status": "expiring_soon",
                    "deadline": _iso_utc(expiry_dt),
                    "recommended_action": "re-capture",
                }
            )

        eligible_active.append(record)

    cleanup_plan.sort(key=lambda item: (str(item["status"]), str(item["deadline"]), str(item["record_id"])))
    return eligible_active, cleanup_plan, excluded_count


def _resolve_scope_filter(
    *,
    repo_root: Path | None,
    scope_keys: Iterable[str] | None,
) -> tuple[str, ...]:
    """Fail-closed scope allowlist: never wildcards across projects or channels."""
    if scope_keys is not None:
        return tuple(dict.fromkeys(str(item).strip() for item in scope_keys if str(item or "").strip()))
    if repo_root is not None:
        identity = resolve_project_identity(repo_root)
        if identity.identity:
            return (f"project:{identity.identity}", *DEFAULT_REFLECT_SCOPE_KEYS)
    return DEFAULT_REFLECT_SCOPE_KEYS


def run_memory_reflect(
    paths: OmhPaths,
    *,
    repo_root: Path | None = None,
    dry_run: bool = True,
    apply_graph: bool = True,
    now: datetime | None = None,
    scope_keys: Iterable[str] | None = None,
    jaccard_threshold: float = DEFAULT_DUPLICATE_JACCARD_THRESHOLD,
) -> dict[str, Any]:
    """Run a deterministic offline reflection/consolidation pass over eligible memory records.

    Never invokes an LLM or network endpoint and never mutates approved memory
    records. Fails closed on scope (defaults to ``("user-global:default",)`` when
    neither ``repo_root`` nor ``scope_keys`` is supplied), enforces principal and
    canonical review/replay eligibility, and rebuilds only the resolved scopes in
    ``<memory_root>/graph.sqlite`` when ``dry_run=False``.
    """
    moment = _utc_now(now)
    snapshot = read_record_store_snapshot((paths.omh_home,))
    scope_filter = _resolve_scope_filter(repo_root=repo_root, scope_keys=scope_keys)

    scoped_records = [
        dict(rec)
        for rec in snapshot.records
        if scope_filter and scope_key_for_record(rec) in scope_filter
    ]
    eligible_records, cleanup_plan, excluded_count = _classify_cleanup_and_active(
        scoped_records,
        reviews=snapshot.reviews,
        operation_states=snapshot.operation_states,
        now=moment,
    )

    # 1. Build/preview bitemporal entity graph strictly for resolved scope_filter.
    in_memory_graph = build_in_memory_graph_snapshot(eligible_records)
    graph_applied = False
    graph_db_location = str(paths.memory_dir / "graph.sqlite")
    if not dry_run and apply_graph:
        sync_result = sync_records_to_graph(
            paths.memory_dir,
            eligible_records,
            rebuild=True,
            scope_keys=scope_filter,
            recorded_at=moment,
        )
        graph_applied = True
        graph_db_location = str(sync_result["db_path"])

    # 2. Duplicate / near-duplicate cluster detection (intra-scope, credential-screened).
    duplicate_clusters = _detect_duplicate_clusters(eligible_records, threshold=float(jaccard_threshold))

    # 3. Contradiction / state-transition candidates (intra-scope).
    contradiction_candidates = _detect_contradiction_candidates(eligible_records, in_memory_graph)

    # 4. Structured reflection insights.
    topic_counts: Counter[str] = Counter()
    for record in eligible_records:
        summary = str(record.get("summary", "") or "")
        subject = str(record.get("subject", "") or "")
        raw_tags = record.get("tags")
        tags = [str(tag) for tag in raw_tags] if isinstance(raw_tags, list) else []
        seen_in_record = {name for name, _etype in extract_entities_from_text(summary, tags=tags, subject=subject)}
        for topic in seen_in_record:
            topic_counts[topic] += 1

    recurring_topics = [
        {"topic": topic, "record_count": count}
        for topic, count in sorted(topic_counts.items(), key=lambda item: (-item[1], item[0]))[:12]
    ]

    active_entity_state = [
        {
            "scope_key": str(edge["scope_key"]),
            "src_entity": str(edge["src_name"]),
            "relation": str(edge["relation"]),
            "dst_entity": str(edge["dst_name"]),
            "record_id": str(edge["record_id"]),
            "valid_from": str(edge["valid_from"]),
        }
        for edge in in_memory_graph["active_edges"][:50]
    ]

    served = read_served_counts(paths.omh_home)
    candidate_rows = recall_candidate_rows(
        eligible_records,
        served,
        held=snapshot.pins,
        now=moment,
    )
    promote_recs = [row for row in candidate_rows if row.get("kind") == "promote_candidate"]
    demote_recs: list[dict[str, Any]] = [row for row in candidate_rows if row.get("kind") == "stale_candidate"]
    for cluster in duplicate_clusters:
        for retire_id in cluster["recommended_retire"]:
            demote_recs.append(
                {
                    "kind": "duplicate_retire_candidate",
                    "record_id": retire_id,
                    "superseded_by_recommendation": cluster["recommended_keep"],
                    "cluster_id": cluster["cluster_id"],
                }
            )

    mode_setting = read_dreaming_mode_setting(paths.hermes_home)
    target_report_path = reflect_report_path(paths.omh_home, paths.hermes_home)
    report: dict[str, Any] = {
        "schema_version": REFLECT_REPORT_SCHEMA_VERSION,
        "generated_at": _iso_utc(moment),
        "dry_run": bool(dry_run),
        "written": False,
        "report_path": str(target_report_path),
        "dreaming_mode": str(mode_setting["mode"]),
        "scope_filter": list(scope_filter),
        "record_count": len(eligible_records),
        "excluded_record_count": excluded_count,
        "graph": {
            "applied": graph_applied,
            "db_path": graph_db_location,
            "entity_count": int(in_memory_graph["entity_count"]),
            "edge_count": int(in_memory_graph["edge_count"]),
            "active_edge_count": int(in_memory_graph["active_edge_count"]),
            "superseded_edge_count": int(in_memory_graph["superseded_edge_count"]),
        },
        "duplicate_clusters": duplicate_clusters,
        "contradiction_candidates": contradiction_candidates,
        "reflect_summary": {
            "recurring_topics": recurring_topics,
            "active_entity_state": active_entity_state,
            "stale_expiring_cleanup_plan": cleanup_plan,
            "promotion_demotion_recommendations": {
                "promote": promote_recs,
                "demote_or_archive": demote_recs,
            },
        },
        "claim_boundary": (
            "Offline deterministic reflection report only: zero LLM calls and zero mutations to "
            "approved memory records. Applying writes only the resolved scopes in the disposable "
            "entity graph and this profile-scoped reflect.json summary."
        ),
    }

    if not dry_run:
        report["written"] = True
        guard_store_write(target_report_path, omh_home=paths.omh_home)
        atomic_write_json(target_report_path, report)

    return report
