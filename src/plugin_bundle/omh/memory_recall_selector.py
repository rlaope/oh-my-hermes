"""Canonical reviewed-memory selection, importable by the installed plugin.

Only stdlib and sibling plugin modules are dependencies. The caller supplies
store snapshots; source freshness performs bounded local read-only hashing.
"""
from __future__ import annotations

import hashlib
import json
import marshal
import math
import os
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .memory_governance import (
    PRINCIPAL_PROJECT_MEMORY_RECORD_SCHEMA_VERSION,
    canonical_memory_scope,
    contains_credential_like_material,
    evaluate_memory_replay,
)
from .memory_graph import (
    graph_db_path,
    query_entity_neighbors,
    scope_key_for_scope,
)
from .memory_principals import audience_policy_digest, parse_principal_context, principal_recall_decision
from .project_identity import RESOLVER_VERSION
from .memory_recall_support import (
    LiveTerms,
    approval_period,
    in_approval_period,
    LEGACY_MEMORY_SCOPE_SCHEMA_VERSION,
    LEGACY_PROJECT_MEMORY_RECORD_SCHEMA_VERSION,
    MEMORY_SCOPE_SCHEMA_VERSION,
    PROJECT_MEMORY_RECALL_PACK_SCHEMA_VERSION,
    PROJECT_MEMORY_RECORD_SCHEMA_VERSION,
    _ADMISSION_VERACITY_DEFAULT_PCT,
    _ADMISSION_VERACITY_WEIGHT_PCT,
    _AGE_TIER_BOUNDS_DAYS,
    _AGE_TIER_WEIGHTS,
    _EXPIRES_SOON_DAYS,
    _FAMILY_MATCH_LIMIT,
    _FAMILY_MIN_NAMES,
    _INSPECTABLE_STALE_REASONS,
    _MEMORY_ATTENTION_RANK,
    _MEMORY_CADENCE_DEFAULTS,
    _MEMORY_PINS_LIMIT,
    _RECALL_BM25_B,
    _RECALL_BM25_K1,
    _RECALL_BM25_RECORD_TYPE_WEIGHT,
    _RECALL_BM25_TAG_WEIGHT,
    _RECALL_COMMON_TERM_MIN_CANDIDATES,
    _RECALL_COMMON_TERM_SHARE_PCT,
    _RECALL_RRF_K,
    _RECALL_RRF_WEIGHTS,
    _RECALL_SCORE_SCALE,
    _TEMPORAL_RELEVANCE_BANDS,
    _REVIEW_DUE_SOON_DAYS,
    _approval_order,
    _attach_recall_ranking,
    _attention_disclosure,
    _cadence_value,
    _competition_ranks,
    _empty_recall_pack,
    _freshness_warnings,
    _memory_query_split,
    _memory_relevance,
    _normalize_evaluator_timestamps,
    _normalize_tags,
    _redact_admitted_text,
    _recall_exclusion,
    _recall_item,
    _record_attention_tier,
    _record_perspective_matches,
    _record_resolution,
    _record_staleness,
    _redacted_metadata_label,
    _replay_evaluation,
    _resolve_query_intent,
    _scope,
    newest_record,
    normalized_summary_key,
    recall_pack_policy,
    record_subject,
)
from .memory_subject_reviews import has_subject_review
from .memory_sqlite_index import (
    DEFAULT_SEMANTIC_THRESHOLD,
    compute_semantic_scores,
    embedding_configured,
)


@dataclass(frozen=True)
class MemoryRecallSelection:
    """Prepared selection, never proof of rendering, host delivery or model use."""

    pack: dict[str, Any]
    scope_allowlist: tuple[dict[str, str], ...]
    scope_status: str
    exclusion_reason_counts: dict[str, int]
    configuration: dict[str, object]
    configuration_id: str
    principal_decision: dict[str, object] = field(default_factory=dict)
    audience_policy_digest: str = ""


def resolve_scope_allowlist(
    allowed_scopes: list[dict[str, str]] | tuple[dict[str, str], ...] | None,
    *,
    required_scope_kinds: tuple[str, ...] = ("project",),
    inspection: bool = False,
) -> tuple[tuple[dict[str, str], ...], str]:
    """Validate explicit labels without deriving authority from stored records.

    Missing, empty or invalid required scope fails closed. Inspection without
    any allowlist is the only wildcard, for the existing operator facade.
    """
    if inspection and allowed_scopes is None:
        return (), "inspection"
    scopes = []
    for raw in allowed_scopes or ():
        if contains_credential_like_material(str(raw)):
            raise ValueError("credential-like recall selector is not allowed")
        try:
            canonical = canonical_memory_scope({**raw})
        except (ValueError, TypeError):
            return (), "unresolved"
        scope = {"kind": str(canonical["kind"]), "ref": str(canonical["ref"])}
        if not scope["ref"].strip():
            return (), "unresolved"
        if scope not in scopes:
            scopes.append(scope)
    if not inspection and sum(scope["kind"] == "project" for scope in scopes) > 1:
        return (), "unresolved"
    if not scopes or any(kind not in {scope["kind"] for scope in scopes} for kind in required_scope_kinds):
        return (), "unresolved"
    return tuple(sorted(scopes, key=lambda scope: (scope["kind"], scope["ref"]))), "resolved"


def _selection_result(
    pack: dict[str, Any], scopes: tuple[dict[str, str], ...], scope_status: str,
    hidden_exclusions: Counter[str], *, limit: int, max_chars: int | None,
    inspection: bool, include_stale: bool, include_archived: bool,
    principal_decision: dict[str, object], audience_digest: str,
    query_fallback: bool = True,
    hybrid_semantic: bool = False,
    graph_expansion: bool = False,
) -> MemoryRecallSelection:
    counts = hidden_exclusions.copy()
    counts.update(str(item["reason"]) for item in pack["excluded_records"])
    configuration = {
        **effective_recall_configuration(),
        "scope_allowlist": list(scopes),
        "project_identity": next((scope["ref"] for scope in scopes if scope["kind"] == "project"), ""),
        "scope_status": scope_status,
        "perspective": pack["perspective"],
        "query_intent": pack["query_intent"],
        "inspection": inspection,
        "include_stale": include_stale,
        "include_archived": include_archived,
        "limit": max(limit, 0),
        "max_chars": max_chars,
        "recall_enabled": bool(pack["enabled"]),
        "due_soon_days": _cadence_value(pack["policy"], "due_soon_days"),
        "principal_decision": {
            key: principal_decision.get(key)
            for key in ("binding_state", "principal_ref", "actor_kind", "shared_surface", "context_digest")
        },
        "audience_policy_digest": audience_digest,
        # Replaces the fallback's rule name only when it is off, so every
        # configuration built with the fallback keeps its earlier identity.
        **({"query_fallback": "off"} if not query_fallback else {}),
        **({"hybrid_semantic": True} if hybrid_semantic else {}),
        **({"graph_expansion": True} if graph_expansion else {}),
    }
    configuration_id = hashlib.sha256(json.dumps(configuration, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return MemoryRecallSelection(
        pack,
        scopes,
        scope_status,
        dict(sorted(counts.items())),
        configuration,
        configuration_id,
        principal_decision,
        audience_digest,
    )


def effective_recall_configuration() -> dict[str, object]:
    """Every constant the recall ladder ranks, decays, and cuts with.

    A retrieval regression report is only comparable against another report
    built under the same retrieval configuration, so the configuration has to
    be readable rather than inferred from the sorted output. Reading the live
    constants here -- not a copy of their values -- is the point: retuning a
    weight changes this projection, which changes the report's configuration
    digest, which is what makes two reports refuse to be compared.
    """
    return {
        "selector_schema_version": "omh_memory_recall_selector/v1",
        "resolver_version": RESOLVER_VERSION,
        "scope_policy": "explicit_allowlist/v1",
        "recall_pack_schema_version": PROJECT_MEMORY_RECALL_PACK_SCHEMA_VERSION,
        "rrf_k": _RECALL_RRF_K,
        "rrf_weights": dict(sorted(_RECALL_RRF_WEIGHTS.items())),
        "relevance": {
            "model": "bm25f_without_idf_whole_multiple_length/v2",
            "k1": _RECALL_BM25_K1,
            "b": _RECALL_BM25_B,
            "tag_weight": _RECALL_BM25_TAG_WEIGHT,
            "record_type_weight": _RECALL_BM25_RECORD_TYPE_WEIGHT,
            "score_scale": _RECALL_SCORE_SCALE,
            "stemmer": "light_english_suffix/v1",
            "cross_language": "unique_ko_en_technical_phrase/v1",
            "explicit_approval_period": "utc_day_or_month/v1",
            "prose_acronyms": "named_half_of_uppercase_pair/v1",
            "record_type_needs_content_hit": True,
            "stemmed_only_overlap": "counts_when_the_pack_has_an_unstemmed_match/v1",
            "temporal_relevance_bands": _TEMPORAL_RELEVANCE_BANDS,
            "primary_key": "coverage_2_per_content_term_plus_1_per_tag/v2",
            "query_closed_lists": "function_words_fillers_ko_runs_prefixes_ja_zh_cuts/v3",
            "listed_terms": "order_within_one_coverage_only/v1",
            "listed_word_kept_when": "no_content_term_past_two_latin_chars_or_all_caps_or_capitalized_mid_sentence/v2",
            "parallel_summaries": {
                "rule": "literal_named_phrase_strict_subset/v1",
                "min_names": _FAMILY_MIN_NAMES,
                "match_limit": _FAMILY_MATCH_LIMIT,
            },
            "store_common_terms": {
                "rule": "never_match_alone_unless_tagged_all_common_kept/v1",
                "population": "live_distinct_candidates/v1",
                "min_candidates": _RECALL_COMMON_TERM_MIN_CANDIDATES,
                "share_pct_exceeded": _RECALL_COMMON_TERM_SHARE_PCT,
            },
        },
        "temporal_recency_weight": 2.0,
        "usage_decay": "last_recalled_age_tiers/v1",
        "approval_order": "utc_instant_naive_as_utc_unknown_oldest/v1",
        "age_tier_bounds_days": list(_AGE_TIER_BOUNDS_DAYS),
        "age_tier_weights": list(_AGE_TIER_WEIGHTS),
        "attention_rank": dict(sorted(_MEMORY_ATTENTION_RANK.items())),
        "admission_veracity_weight_pct": dict(sorted(_ADMISSION_VERACITY_WEIGHT_PCT.items())),
        "admission_veracity_default_pct": _ADMISSION_VERACITY_DEFAULT_PCT,
        "pins_limit": _MEMORY_PINS_LIMIT,
        "inspectable_stale_reasons": sorted(_INSPECTABLE_STALE_REASONS),
        "expires_soon_days": _EXPIRES_SOON_DAYS,
        "review_due_soon_days": _REVIEW_DUE_SOON_DAYS,
        "cadence_defaults": dict(sorted(_MEMORY_CADENCE_DEFAULTS.items())),
        # Behaviour switches with no tunable constant: naming them here is
        # what makes a report built before either existed refuse comparison.
        "query_fallback": "active_tier_unless_unstemmed_common_terms_only/v2",
        "duplicate_collapse": "normalized_exact_match/v1",
        "subject_collapse": "newest_reviewed_per_scope_subject_with_loss_guard/v3",
        "subject_score_transfer": "kept_record_shares_a_query_term/v1",
    }


def recall_revision(record: Mapping[str, Any]) -> str:
    """What a record says as served: its stored revision and the text a pack renders.

    The live provider skips a record it already put into the conversation
    (`session_served`) until this changes. The stored `revision` moves when the
    operator lifecycle rewrites a record; the summary, type and open/settled
    state (`staleness.resolution`, where the store keeps it) are what the
    rendered element carries, so an edit that leaves the revision alone still
    counts. Confirming an open record settles it, so it is served once more,
    now without its open marker; confirming a settled one changes nothing.
    """
    revision = record.get("revision")
    revision = revision if isinstance(revision, int) and not isinstance(revision, bool) else 0
    staleness = record.get("staleness")
    resolution = _record_resolution(staleness if isinstance(staleness, Mapping) else {})
    rendered = json.dumps(
        [str(record.get("summary", "") or ""), str(record.get("record_type", "") or ""), resolution],
        ensure_ascii=False,
    )
    return f"{revision}:{hashlib.sha256(rendered.encode('utf-8')).hexdigest()[:16]}"


def _subject_group(record: dict[str, Any]) -> tuple[str, str, str] | None:
    """(scope kind, scope ref, subject) for a record that declares a subject."""
    subject = record_subject(record)
    if not subject:
        return None
    scope = record.get("scope") if isinstance(record.get("scope"), dict) else {}
    return (str(scope.get("kind", "")), str(scope.get("ref", "")), subject)


def _current_subject_holders(pool: list[dict[str, Any]]) -> dict[tuple[str, str, str], str]:
    """The record id that holds each (scope kind, scope ref, subject) now.

    A subject is the slug the model declared at capture (`deploy-branch`), so
    two records in one scope carrying it are two values of one thing, and only
    the newest (`newest_record`) is current. The pool is every record the lens
    admits that is still in the store -- whatever its attention tier or
    eligibility -- so a superseded value cannot come back when the newest one
    expires, goes stale or is archived; the subject still says it was replaced.
    Only two structured fields are read, never the summaries, and a record
    with no subject never joins a group.
    """
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for record in pool:
        group = _subject_group(record)
        if group is not None:
            groups.setdefault(group, []).append(record)
    return {group: str(newest_record(members).get("record_id", "")) for group, members in groups.items()}


_Candidate = tuple[dict[str, Any], dict[str, object], dict[str, object], str, bool]


def _rank_label(record: dict, evaluation: dict) -> str:
    """Reuse only the private memo's checked label. Public items redact again."""
    if "_checked_label" in evaluation:
        return evaluation["_checked_label"]
    return _redacted_metadata_label(record.get("record_id", ""))


def _rank_item(index: int, candidate: _Candidate, score: int) -> dict[str, Any]:
    """Only fields used before the budget cut. Never return this internal row."""
    record, evaluation, _, tier, _ = candidate
    # For exact string summaries, eligible means the full admission scan
    # (including all credential patterns) already accepted this value. This
    # private key is only used for duplicate grouping and the budget. The
    # public item still redacts the original immediately before delivery.
    summary = record.get("summary", "")
    ranked_summary = (
        summary[:500] if evaluation.get("eligible") is True and type(summary) is str
        else _redact_admitted_text(str(summary))
    )
    return {
        "index": index,
        "record_id": _rank_label(record, evaluation),
        "summary": ranked_summary,
        "approved_at": _redact_admitted_text(str(record.get("approved_at", ""))),
        "admission_mode": evaluation.get("admission_mode", ""),
        "attention_tier": tier,
        "score": score,
    }


def _collapse_duplicate_summaries(
    included: list[dict[str, Any]], candidates: list[_Candidate], *, pins: set[str],
    index_terms: LiveTerms | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, object]]]:
    """One pack slot per normalized summary; the others are named, not dropped.

    Two approved records saying the same thing would spend two slots of the
    budget on one fact. Capture already flags the second as `duplicate_of`,
    but review may approve both, so the pack keeps one: a pinned record first
    (a pin is the operator's explicit anchor), then the newest `approved_at`,
    then the smaller record id. The match is exact after normalization --
    never similarity -- so two facts that merely look alike both stay.
    """
    # In the common case each summary occurs exactly once. Allocate a
    # group only on a second occurrence and keep the original item order.
    first: dict[str, dict[str, Any]] = {}
    groups: dict[str, list[dict[str, Any]]] = {}
    summary_key = index_terms.summary_key if index_terms else normalized_summary_key
    for item in included:
        key = summary_key(item["summary"])
        if key:
            previous = first.setdefault(key, item)
            if previous is not item:
                groups.setdefault(key, [previous]).append(item)
    if not groups:
        return included, []
    keep_by_id: dict[str, str] = {}
    for group in groups.values():
        # max() returns the first maximal element, so sorting by record id
        # first makes the smaller id win an equal (pinned, approved_at) pair.
        kept = max(
            sorted(group, key=lambda item: str(item.get("record_id", ""))),
            key=lambda item: (str(item.get("record_id", "")) in pins, _approval_order(item)),
        )
        for item in group:
            if item is not kept:
                keep_by_id[str(item.get("record_id", ""))] = str(kept.get("record_id", ""))
    remaining: list[dict[str, Any]] = []
    duplicates: list[dict[str, object]] = []
    for item in included:
        record_id = str(item.get("record_id", ""))
        if record_id not in keep_by_id:
            remaining.append(item)
            continue
        record, evaluation, staleness, _, _ = candidates[item["index"]]
        entry = _recall_exclusion(record, evaluation, staleness=staleness, reason="duplicate_record")
        entry["duplicate_of"] = keep_by_id[record_id]
        duplicates.append(entry)
    return remaining, duplicates


def _evaluate_memory_artifact(
    artifact: dict[str, Any],
    *,
    operation_states: dict[str, str] | None = None,
    now: datetime | None = None,
    requested_scope: dict[str, object] | None = None,
    review_resolver: dict[str, dict[str, object]] | None = None,
    conflict_ids: set[str] | None = None,
    stale_override: dict[str, object] | None = None,
    run_id: str | None = None,
) -> dict[str, object]:
    evaluator_artifact = _normalize_evaluator_timestamps(artifact)
    if evaluator_artifact.get("schema_version") == LEGACY_MEMORY_SCOPE_SCHEMA_VERSION:
        # Governance has one legacy reason code for v1 project records. Map
        # the preserved v1 scope schema into that read-only compatibility
        # classification rather than coercing it into an invalid v2 artifact.
        evaluator_artifact = {**evaluator_artifact, "schema_version": LEGACY_PROJECT_MEMORY_RECORD_SCHEMA_VERSION}
    result = evaluate_memory_replay(
        evaluator_artifact,
        now=now,
        requested_scope=requested_scope,
        review_resolver=review_resolver,
        conflict_ids=conflict_ids,
        stale_override=stale_override,
        run_id=run_id,
    )
    admission = artifact.get("admission")
    review_id = admission.get("review_id") if isinstance(admission, dict) else ""
    if (
        result.get("eligible") is True
        and artifact.get("schema_version") in {
            PROJECT_MEMORY_RECORD_SCHEMA_VERSION,
            PRINCIPAL_PROJECT_MEMORY_RECORD_SCHEMA_VERSION,
            MEMORY_SCOPE_SCHEMA_VERSION,
        }
        and (not isinstance(review_id, str) or not review_id or not review_resolver or review_id not in review_resolver)
    ):
        # The core boundary supplies a resolver, so an approval without its
        # immutable review record cannot become eligible through an omitted id.
        result = {**result, "eligible": False, "reason_code": "review_not_found"}
    operation_id = artifact.get("operation_id")
    if result.get("eligible") is True and isinstance(operation_id, str) and operation_id:
        if not operation_states or operation_states.get(operation_id) != "completed":
            result = {**result, "eligible": False, "reason_code": "operation_incomplete"}
    return _replay_evaluation(artifact, result)


def _apply_hybrid_rrf_ranking(
    items: list[dict[str, object]],
    *,
    lexical_coverage: Mapping[str, int],
    lexical_scores: Mapping[str, int],
    semantic_scores: Mapping[str, float],
    semantic_threshold: float,
    recency_weight: float,
    temporal: bool,
) -> None:
    """Fuse lexical and above-threshold semantic ranks via RRF when hybrid retrieval is active."""
    if not items:
        return
    lex_items = [item for item in items if int(lexical_scores.get(str(item.get("record_id", "")), 0)) > 0]
    lex_ranks = _competition_ranks(
        lex_items,
        lambda item: (
            int(lexical_coverage.get(str(item.get("record_id", "")), 0)),
            int(lexical_scores.get(str(item.get("record_id", "")), 0)),
        ),
    )
    sem_map = {
        str(item.get("record_id", "")): float(semantic_scores[str(item.get("record_id", ""))])
        for item in items
        if str(item.get("record_id", "")) in semantic_scores
        and float(semantic_scores[str(item.get("record_id", ""))]) >= semantic_threshold
    }
    sem_items = [item for item in items if str(item.get("record_id", "")) in sem_map]
    sem_ranks = _competition_ranks(
        sem_items,
        lambda item: round(sem_map[str(item.get("record_id", ""))], 6),
    )
    hybrid_micro: dict[str, int] = {}
    for item in items:
        rid = str(item.get("record_id", ""))
        total = 0.0
        if rid in lex_ranks:
            total += 1.0 / (_RECALL_RRF_K + lex_ranks[rid])
        if rid in sem_ranks:
            total += 1.0 / (_RECALL_RRF_K + sem_ranks[rid])
        hybrid_micro[rid] = round(total * 1_000_000)

    best_hybrid = max(hybrid_micro.values(), default=0)

    def _hybrid_key(item: dict[str, object]) -> int:
        score = hybrid_micro[str(item.get("record_id", ""))]
        if temporal and best_hybrid > 0:
            return -(((best_hybrid - score) * _TEMPORAL_RELEVANCE_BANDS) // best_hybrid)
        return score

    hybrid_rel_ranks = _competition_ranks(items, _hybrid_key)
    for item in items:
        rid = str(item.get("record_id", ""))
        ranking = item.get("ranking")
        if not isinstance(ranking, dict):
            continue
        rel_rank = hybrid_rel_ranks[rid]
        rec_rank = int(ranking.get("recency_rank", 1))
        use_rank = int(ranking.get("usage_rank", 1))
        age_tier = int(ranking.get("age_tier", 0))
        veracity_pct = int(ranking.get("veracity_weight_pct", _ADMISSION_VERACITY_DEFAULT_PCT))
        fused = (
            _RECALL_RRF_WEIGHTS["relevance"] / (_RECALL_RRF_K + rel_rank)
            + recency_weight / (_RECALL_RRF_K + rec_rank)
            + _RECALL_RRF_WEIGHTS["usage"] / (_RECALL_RRF_K + use_rank)
        )
        age_weight = _AGE_TIER_WEIGHTS[age_tier] if 0 <= age_tier < len(_AGE_TIER_WEIGHTS) else 1.0
        ranking["relevance_rank"] = rel_rank
        ranking["rrf_score_micro"] = round(fused * 1_000_000)
        ranking["decayed_score_micro"] = round(fused * age_weight * (veracity_pct / 100) * 1_000_000)
        ranking["hybrid_rrf_micro"] = hybrid_micro[rid]
        if rid in semantic_scores:
            ranking["semantic_score"] = round(float(semantic_scores[rid]), 4)
        if int(item.get("score", 0) or 0) <= 0 and rid in sem_map:
            item["score"] = max(1, round(sem_map[rid] * _RECALL_SCORE_SCALE))


_GRAPH_EXPANSION_MAX_RECORDS = 12
_GRAPH_DIRECT_RESCUE_SCORE = 2
_GRAPH_HOP1_RESCUE_SCORE = 1


def _resolve_graph_hops(
    query: str,
    *,
    scopes: tuple[dict[str, str], ...],
    memory_dirs: Sequence[Any],
    record_memory_dirs: Mapping[str, Any] | None,
) -> dict[str, int]:
    """Read-only 1-hop entity graph expansion across existing ``graph.sqlite`` stores.

    Strictly enforces ``no_disk_writes=True`` (zero ``-shm`` creation even on warm WAL),
    never crosses resolved ``scopes``, and returns ``{}`` immediately when no
    ``graph.sqlite`` file exists so fixture stores without a graph remain byte-identical.
    """
    if not str(query or "").strip() or not memory_dirs or not scopes:
        return {}
    scope_keys = tuple(
        dict.fromkeys(
            key for scope in scopes if (key := scope_key_for_scope(scope))
        )
    )
    if not scope_keys:
        return {}
    seen_dirs: set[str] = set()
    hops: dict[str, int] = {}
    for raw_dir in memory_dirs:
        mem_dir = Path(os.path.abspath(Path(raw_dir).expanduser()))
        dir_key = str(mem_dir)
        if dir_key in seen_dirs:
            continue
        seen_dirs.add(dir_key)
        db_path = graph_db_path(mem_dir)
        try:
            os.lstat(db_path)
        except OSError:
            continue
        try:
            result = query_entity_neighbors(
                mem_dir,
                query,
                scope_keys,
                active_only=True,
                no_disk_writes=True,
                max_records=_GRAPH_EXPANSION_MAX_RECORDS,
            )
        except (OSError, ValueError):
            continue
        for hop, key in ((0, "direct_record_ids"), (1, "expanded_record_ids")):
            for raw_id in result.get(key, ()) or ():
                rid = str(raw_id or "")
                if not rid:
                    continue
                # Normalize only graph hits. Most stores have no graph at all.
                owner = record_memory_dirs.get(rid) if record_memory_dirs else None
                if owner is not None and os.path.abspath(Path(owner).expanduser()) != dir_key:
                    continue
                prev = hops.get(rid)
                if prev is None or hop < prev:
                    hops[rid] = hop
    return hops


@dataclass(repr=False)
class LiveReplayMemo:
    """Results for one provider's private, immutable decoded rows only.

    The reader discards these references on any replacement of either
    directory. A lens is always applied before lookup. A fresh decision
    with no clock, local source or pending operation to consult is valid
    for exactly these two objects or the same packed record and review
    contents. Render timestamps still belong to now.
    """

    entries: dict[str, tuple[dict, dict, dict, dict]] = field(default_factory=dict)
    terms: LiveTerms = field(init=False)
    packed: bool = False
    packed_entries: dict[bytes, bytes] = field(default_factory=dict)
    remaining: int = 64 * 1024 * 1024

    def __post_init__(self) -> None:
        self.terms = LiveTerms(packed=self.packed)

    @staticmethod
    def _pair_key(record: dict, review: dict) -> bytes | None:
        # Version 2 encodes the complete JSON trees independently of string
        # interning or object sharing. A different home can own the same ID.
        try:
            return hashlib.sha256(marshal.dumps((record, review), 2)).digest()
        except (ValueError, OverflowError, RecursionError):
            return None

    def _restore_pair(self, key: bytes) -> tuple[dict, dict] | None:
        # Only our own in-process serialization, never external bytes.
        data = self.packed_entries.get(key)
        return marshal.loads(data) if data is not None else None

    def lookup(self, record: dict, review: dict | None) -> tuple[dict, dict] | None:
        if review is None:
            return None
        if self.packed:
            if not self.packed_entries:
                return None
            key = self._pair_key(record, review)
            return self._restore_pair(key) if key is not None else None
        entry = self.entries.get(record["record_id"])
        if entry is not None and entry[0] is record and entry[1] is review:
            return entry[2], entry[3]
        return None

    def remember(self, record: dict, review: dict, evaluation: dict, freshness: dict) -> bytes | None:
        if not evaluation.get("eligible") or freshness.get("state") != "fresh" or freshness.get("reason"):
            return
        if record.get("operation_id") or record.get("source_evidence") or freshness.get("resolution"):
            return
        for key, name in (("ttl", "expires_at"), ("retention", "expires_at"), ("revalidation", "deadline"),
                          ("staleness", "stale_after"), ("staleness", "review_due_at")):
            value = record.get(key)
            if value and (not isinstance(value, dict) or value.get(name)):
                return
        # The credential scanner's small process cache turns over on a large
        # store. Retain only its projected label alongside the exact pair that
        # justified it. Annotate this selection's private evaluation too, so
        # the first ranking pass does not rescan the entire set of IDs.
        # Packed entries charge these bytes to the same limit.
        label = record.get("record_id")
        if type(label) is str and len(label) <= 256:
            evaluation["_checked_label"] = _redacted_metadata_label(label)
        if self.packed:
            # Never retain hydrated rows via memo entries. Bound both keys
            # and values independently of the size of the source window.
            if self.remaining <= 0 or len(self.packed_entries) >= 131_072:
                return
            key = self._pair_key(record, review)
            if key is None:
                return
            if key in self.packed_entries:
                return key
            try:
                data = marshal.dumps((evaluation, freshness), 4)
            except (ValueError, OverflowError, RecursionError):
                return
            if len(key) + len(data) <= self.remaining:
                self.remaining -= len(key) + len(data)
                self.packed_entries[key] = data
                return key
            return
        self.entries[record["record_id"]] = (record, review, evaluation, freshness)


def _live_exclusion(
    record: dict[str, Any], evaluation: dict[str, object], *, staleness: dict[str, object], reason: str | None = None,
) -> dict[str, object]:
    """The provider consumes IDs and reasons, never the full audit for fresh omissions.

    Keep the ordinary projection for every ineligible or ageing fact. Its
    evidence drives freshness warnings. No external pack uses this path.
    """
    if evaluation.get("eligible") is not True or staleness.get("state") != "fresh":
        return _recall_exclusion(record, evaluation, staleness=staleness, reason=reason)
    return {
        "record_id": _rank_label(record, evaluation),
        "reason": reason or str(evaluation["reason_code"]),
        "eligibility_reason": str(evaluation["reason_code"]),
    }


def select_memory_recall(
    records: list[dict[str, Any]],
    query: str = "",
    *,
    allowed_scopes: list[dict[str, str]] | tuple[dict[str, str], ...] | None = None,
    required_scope_kinds: tuple[str, ...] = ("project",),
    inspection: bool = False,
    review_resolver: dict[str, dict[str, object]] | None = None,
    operation_states: dict[str, str] | None = None,
    policy: dict[str, object] | None = None,
    usage: Mapping[str, Mapping[str, object]] | None = None,
    pins: set[str] | None = None,
    executor_target: str = "generic",
    session_id: str = "",
    limit: int = 6,
    max_chars: int | None = None,
    include_stale: bool = False,
    include_archived: bool = False,
    attention_override: dict[str, str] | None = None,
    now: datetime | None = None,
    stale_override: dict[str, object] | None = None,
    run_id: str | None = None,
    observer: str | None = None,
    observed: str | None = None,
    query_intent: str | None = None,
    principal_context: dict[str, object] | None = None,
    shared_surface: bool = False,
    query_fallback: bool = True,
    session_served: Mapping[str, str] | None = None,
    semantic_scores: Mapping[str, float] | None = None,
    embed_fn: Callable[[str], Sequence[float] | None] | None = None,
    semantic_threshold: float = DEFAULT_SEMANTIC_THRESHOLD,
    memory_dirs: Sequence[Any] = (),
    record_memory_dirs: Mapping[str, Any] | None = None,
    write_cache: bool = True,
    subject_guards: Sequence[dict[str, Any]] = (),
    _live_receipt: bool = False,
    _replay_memo: LiveReplayMemo | None = None,
    _packed_pair_keys: list[bytes | None] | None = None,
    _decoded_slots: tuple[tuple[str, str], ...] | None = None,
) -> MemoryRecallSelection:
    """One read-only eligibility/ranking/budget contract for every recall surface.

    Delivery requires resolved explicit scopes. Inspection is an explicit,
    read-only compatibility affordance and must never be served as live recall.
    Foreign IDs/content are omitted; only aggregate exclusion counts survive.

    ``query_fallback`` False is the live per-turn and tool recall contract: a
    query with no indexable terms (or none at all) serves pinned records only,
    and a query that matches nothing serves no active-tier fallback. Tool
    recall uses it; the live turn, handoffs, the CLI and inspection keep the
    default. ``session_served`` maps the records a conversation already holds
    to their `recall_revision` (shown in full) or ``listed:<revision>`` (withheld
    by an earlier unanswered pack). A record still at that revision is excluded
    as `served_this_session`, and a listed one as `listed_this_session` when
    the query did not answer the pack; a query that does answer it still gets
    the record in full. For an answered query the exclusion runs before the
    budget cut, so the slot goes to the next match; for an unanswered one
    after it, so the list never grows into further records.
    """
    exclusion_row = _live_exclusion if _live_receipt and not inspection else _recall_exclusion
    policy = dict(policy) if policy is not None else {"recall_enabled": True, **_MEMORY_CADENCE_DEFAULTS}
    now = now if now is not None else datetime.now(timezone.utc)
    scopes, scope_status = resolve_scope_allowlist(allowed_scopes, required_scope_kinds=required_scope_kinds, inspection=inspection)
    hidden_exclusions: Counter[str] = Counter()
    if not inspection and include_stale:
        raise ValueError("include_stale is inspection-only")
    primary_scope = next((scope for scope in scopes if scope["kind"] == "project"), scopes[0] if scopes else {})
    scope_kind = primary_scope.get("kind")
    scope_ref = primary_scope.get("ref")
    structural_selectors = (scope_kind, scope_ref, observer, observed)
    if any(
        value is not None and contains_credential_like_material(str(value))
        for value in structural_selectors
    ):
        raise ValueError("credential-like recall selector is not allowed")
    executor_target = _redacted_metadata_label(executor_target)
    session_id = _redacted_metadata_label(session_id)
    scope_kind = _redacted_metadata_label(scope_kind) if scope_kind is not None else None
    scope_ref = _redacted_metadata_label(scope_ref) if scope_ref is not None else None
    # Lens labels normalize exactly like capture labels: capture lowercases
    # and strips, so a raw "--observed Codex" here would silently match
    # nothing and read as "never captured".
    observer = _redacted_metadata_label(str(observer or "").strip().lower()) or None
    observed = _redacted_metadata_label(str(observed or "").strip().lower()) or None
    if not inspection and observed is None:
        observed = str(executor_target or "").strip().lower() or "choose"
    query_intent = _resolve_query_intent(query, query_intent)
    period = approval_period(query, now) if query_intent == "temporal" else None
    parsed_principal = parse_principal_context(principal_context, expected_session=session_id)
    principal_ref = str(parsed_principal.get("principal", "")) if parsed_principal is not None else ""
    actor_kind = str(parsed_principal.get("actor_kind", "unknown")) if parsed_principal is not None else "unknown"
    principal_counts: Counter[str] = Counter()
    allowed_identity_count = 0
    audience_digests: set[str] = set()
    context_projection = {
        key: parsed_principal.get(key)
        for key in ("principal", "profile_ref", "surface_ref", "session_ref", "turn_ref", "actor_kind", "binding_state")
    } if parsed_principal is not None else {}
    principal_metadata = {
        "binding_state": str(parsed_principal.get("binding_state", "unbound")) if parsed_principal is not None else "unbound",
        "principal_ref": principal_ref or None,
        "actor_kind": actor_kind,
        "shared_surface": bool(shared_surface),
        "context_digest": hashlib.sha256(json.dumps(context_projection, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest(),
    }
    task_ref = {
        "sha256": hashlib.sha256(query.encode("utf-8")).hexdigest() if query else "",
        "length": len(query),
        "query_supplied": bool(query),
    }
    if scope_status == "unresolved" or not bool(policy.get("recall_enabled", True)):
        pack = _empty_recall_pack(
            policy,
            executor_target=executor_target,
            session_id=session_id,
            task_ref=task_ref,
            scope_kind=scope_kind,
            scope_ref=scope_ref,
            reason="scope_unresolved" if scope_status == "unresolved" else "project_memory_disabled",
        )
        pack["perspective"] = {"observer": observer or "", "observed": observed or ""}
        pack["query_intent"] = query_intent
        return _selection_result(
            pack,
            scopes,
            scope_status,
            hidden_exclusions,
            limit=limit,
            max_chars=max_chars,
            inspection=inspection,
            include_stale=include_stale,
            include_archived=include_archived,
            principal_decision={**principal_metadata, "allowed_count": 0, "denied_count": 0, "reason_counts": {}},
            audience_digest=hashlib.sha256(b"").hexdigest(),
            query_fallback=query_fallback,
        )
    pins = set(pins or ())
    usage = usage or {}
    included: list[dict[str, Any]] = []
    ordered_exclusions: list[dict[str, object] | int] = []
    no_overlap_active: list[int] = []
    archived_excluded = 0
    # Relevance is scored against the whole eligible candidate set (length is
    # normalized against its average summary), so the first pass
    # decides lens, tier and eligibility and holds each record's outcome as a
    # step; the second pass resolves the steps in store order, which keeps the
    # order of `excluded_records` exactly what one pass produced.
    # Store exclusions directly and refer to eligible records by index.
    steps: list[dict[str, object] | int] = []
    candidates: list[_Candidate] = []
    subject_indexes: list[int] = []
    # Every lens-admitted record that declares a subject, whatever its tier or
    # eligibility: the subject collapse decides "current" over all of them.
    subject_pool: list[dict[str, Any]] = []
    # A channel named in the allowlist admits its own identity-unbound records
    # on a shared surface; no other scope does (`principal_recall_decision`).
    channel_scopes = tuple(scope for scope in scopes if scope["kind"] == "channel")
    if not _live_receipt or inspection or stale_override or shared_surface:
        _replay_memo = None
    evaluated_at = now.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if _replay_memo is not None else ""
    due_days = _cadence_value(policy, "due_soon_days")
    if _replay_memo is None or not _replay_memo.entries or attention_override or not review_resolver:
        _decoded_slots = None
    # Count the original positions before applying any lens or policy.
    # An admitted subset may change on every render of the same pages.
    for position, record in enumerate(records):
        identity_decision = principal_recall_decision(record, parsed_principal, shared_surface=shared_surface, channel_scopes=channel_scopes)
        reason_code = str(identity_decision["reason_code"])
        principal_counts[reason_code] += 1
        if not bool(identity_decision["allowed"]):
            hidden_exclusions[reason_code] += 1
            continue
        allowed_identity_count += 1
        audience_digests.add(audience_policy_digest(record))
        if (scopes or not inspection) and record.get("scope") not in scopes:
            hidden_exclusions["scope_mismatch"] += 1
            continue
        # The owner read window can precompute review IDs and tiers for
        # records with no perspective or subject. Check the principal and
        # scope above on every turn, then require the same two objects as
        # normal replay. A clock, operation or changed review is a miss.
        if _decoded_slots is not None:
            review_id, tier = _decoded_slots[position]
            pair = _replay_memo.lookup(record, review_resolver.get(review_id))
            if pair is not None:
                steps.append(len(candidates))
                candidates.append((record, {**pair[0], "evaluated_at": evaluated_at}, pair[1], tier, False))
                continue
        # Perspective mismatch skips silently, exactly like scope mismatch:
        # the record belongs to another actor's lens, not to this pack.
        if not _record_perspective_matches(record, observer=observer, observed=observed):
            hidden_exclusions["perspective_mismatch"] += 1
            continue
        subject = record_subject(record)
        attention_tier = _record_attention_tier(record, override=attention_override)
        if attention_tier == "archive" and not include_archived:
            if subject and has_subject_review(record, review_resolver):
                subject_pool.append(record)
            # Archive is an attention tier, not a deletion. The record stays
            # in `records/`, stays readable, and returns to any pack built
            # with include_archived -- but it leaves the default working
            # context NAMED, never silently, so the operator can always see
            # what the archive is holding back.
            steps.append({
                "record_id": _redacted_metadata_label(record.get("record_id", "")),
                "reason": "archived_tier",
                "staleness": {"state": "not_checked"},
            })
            archived_excluded += 1
            continue
        memoized = None
        review = None
        if _replay_memo is not None and review_resolver:
            admission = record.get("admission")
            review_id = admission.get("review_id") if isinstance(admission, dict) else None
            if isinstance(review_id, str):
                review = review_resolver.get(review_id)
                if _packed_pair_keys is None:
                    memoized = _replay_memo.lookup(record, review)
                elif review is not None and (key := _packed_pair_keys[position]) is not None:
                    memoized = _replay_memo._restore_pair(key)
        if memoized is not None:
            evaluation = {**memoized[0], "evaluated_at": evaluated_at}
            staleness = memoized[1]
        else:
            evaluation = _evaluate_memory_artifact(
                record,
                operation_states=operation_states,
                now=now,
                requested_scope=record.get("scope") if not inspection or scopes else None,
                review_resolver=review_resolver,
                stale_override=stale_override,
                run_id=run_id,
            )
            staleness = _record_staleness(record, now=now, due_soon_days=due_days)
            if _replay_memo is not None and review is not None:
                key = _replay_memo.remember(record, review, evaluation, staleness)
                if key is not None and _packed_pair_keys is not None:
                    _packed_pair_keys[position] = key
        # An eligible replay has already verified the review and digest.
        # Expired and stale replacements still hold their subject, but
        # an unreviewed artifact cannot suppress an approved neighbor.
        if subject and (evaluation["eligible"] or has_subject_review(record, review_resolver)):
            subject_pool.append(record)
        # Source-evidence freshness gates recall exactly like the time
        # deadline does. The shared evaluator only knows deadlines, so the
        # verdict `_record_staleness` derived from the record's own recorded
        # digest is folded into the same eligibility decision here rather
        # than becoming a second, quieter notion of stale.
        source_state = str(staleness.get("source_state", ""))
        if bool(evaluation["eligible"]) and source_state in {"changed", "unreadable"}:
            evaluation = {
                **evaluation,
                "eligible": False,
                "reason_code": "source_changed" if source_state == "changed" else "source_unverifiable",
            }
        # The open ceiling is NOT folded here: the shared evaluator decides
        # `unresolved_expired` beside `expired_*` (so recall, `memory status`,
        # and the bridge agree), and the staleness verdict mirrors it the way
        # it mirrors the retention classifier. It is terminal exactly like a
        # retention expiry -- not inspectable through --include-stale, never
        # resurrected by a confirm -- so the operator sees that a question
        # died unanswered rather than that a fact aged out.
        if not bool(evaluation["eligible"]):
            # --include-stale is an inspection affordance: it surfaces
            # records whose ONLY problem is unconfirmed freshness -- a passed
            # revalidation deadline or a moved source -- carrying their
            # ineligible replay evidence so the pack cannot be attached to a
            # handoff. Expired and otherwise-ineligible records stay excluded
            # regardless.
            if not include_stale or str(evaluation.get("reason_code", "")) not in _INSPECTABLE_STALE_REASONS:
                steps.append(exclusion_row(record, evaluation, staleness=staleness))
                continue
        if subject:
            subject_indexes.append(len(candidates))
        steps.append(len(candidates))
        candidates.append((record, evaluation, staleness, attention_tier, not evaluation["eligible"]))
    # A review that was verified in this store and has since disappeared
    # can only withhold earlier values in the same lens. Its ID and text
    # must never enter the candidate set, receipt or score transfer.
    guarded_holders: set[tuple[tuple[str, str, str], str]] = set()
    visible_holders = {
        (_subject_group(record), str(record["record_id"])) for record in subject_pool
    } if subject_guards else set()
    for guard in subject_guards:
        if (scopes or not inspection) and guard.get("scope") not in scopes:
            continue
        if not _record_perspective_matches(guard, observer=observer, observed=observed):
            continue
        decision = principal_recall_decision(
            guard, parsed_principal, shared_surface=shared_surface, channel_scopes=channel_scopes,
        )
        group = _subject_group(guard)
        if decision["allowed"] and group is not None and (group, guard["record_id"]) not in visible_holders:
            subject_pool.append(guard)
            guarded_holders.add((group, str(guard["record_id"])))
    holders = _current_subject_holders(subject_pool)
    replaced_by: dict[int, str] = {}
    group_members: dict[tuple[str, str, str], list[int]] = {}
    for index in subject_indexes:
        candidate = candidates[index]
        group = _subject_group(candidate[0])
        if group is None:
            continue
        group_members.setdefault(group, []).append(index)
        holder = holders.get(group, "")
        if holder and holder != str(candidate[0].get("record_id", "")):
            replaced_by[index] = holder
    # Which query terms are store-common is counted only over the records this
    # pack could serve: a subject's old values and inspection-only records are
    # scored, but they never make a word common.
    live = [not candidate[4] and index not in replaced_by for index, candidate in enumerate(candidates)]
    # Resolve corrections using *all* visible holders first. A past window
    # never resurrects a superseded fact. Explicit pins remain anchors.
    outside = {
        index for index, candidate in enumerate(candidates)
        if candidate[0].get("record_id") not in pins and not in_approval_period(candidate[0], period)
    } if period else set()
    for index in outside:
        live[index] = False
    relevance = _memory_relevance(
        [candidate[0] for candidate in candidates], period[2] if period else query, live,
        index_terms=_replay_memo.terms if _replay_memo is not None else None,
    )
    scores, unstemmed, coverage = list(relevance.scores), relevance.unstemmed, list(relevance.coverage)
    common_only = list(relevance.common_only)
    common_terms_only_excluded = False
    # The current value of a subject takes the best (coverage, score) in its
    # group, but only when it shares a query term itself: a query that names
    # the old wording still finds the new value of the same thing, while a
    # record that matches nothing is never pulled in on another record's words
    # (two facts given one slug by mistake must not serve the unrelated one).
    # A store-common word counts as shared: a current value that met the query
    # only on one (`common_only`) takes an older value's match on another
    # word, and is then a match, not `common_terms_only`.
    for members in group_members.values():
        best = max((coverage[index], scores[index]) for index in members)
        for index in members:
            if index not in replaced_by and (scores[index] > 0 or common_only[index]) and best[1] > 0:
                coverage[index], scores[index] = best
                common_only[index] = False
    # A stemmed-only match counts as overlap only when some live candidate also
    # shares an unstemmed query token. Otherwise the query met the store only
    # through a suffix rule (stats -> stat -> "State is kept in Redux"), and it
    # falls back to the active tier exactly as a query matching nothing does;
    # the stemmed matches keep their scores, so they lead that pack. A record
    # that met the query only on store-common words (`common_only`, score 0)
    # keeps its unstemmed flag, so one that writes such a word as the query
    # does counts here.
    unstemmed_somewhere = any(unstemmed[index] for index in range(len(candidates)) if live[index])
    resolved_semantic: dict[str, float] = {}
    if query and str(query).strip():
        if semantic_scores is not None:
            for rid, val in semantic_scores.items():
                if not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(float(val)):
                    resolved_semantic[str(rid)] = max(-1.0, min(1.0, float(val)))
        elif embed_fn is not None or embedding_configured():
            eligible_records = [
                candidates[index][0]
                for index in range(len(candidates))
                if index not in replaced_by
            ]
            resolved_semantic = compute_semantic_scores(
                eligible_records,
                query,
                memory_dirs=memory_dirs,
                record_memory_dirs=record_memory_dirs,
                embed_fn=embed_fn,
                write_cache=write_cache,
            )

    def semantic_match(index: int) -> bool:
        if not resolved_semantic:
            return False
        rid = str(candidates[index][0].get("record_id", ""))
        return resolved_semantic.get(rid, -1.0) >= semantic_threshold

    resolved_graph_hops = _resolve_graph_hops(
        query,
        scopes=scopes,
        memory_dirs=memory_dirs,
        record_memory_dirs=record_memory_dirs,
    )

    def graph_match(index: int) -> bool:
        if not resolved_graph_hops:
            return False
        rid = str(candidates[index][0].get("record_id", ""))
        return rid in resolved_graph_hops

    raw_unqueried = not _memory_query_split(query)[0]
    any_semantic_match = bool(resolved_semantic) and any(
        semantic_match(index) for index in range(len(candidates)) if index not in replaced_by
    )
    any_graph_match = bool(resolved_graph_hops) and any(
        graph_match(index) for index in range(len(candidates)) if index not in replaced_by
    )
    if raw_unqueried and (any_semantic_match or any_graph_match):
        # Non-empty query whose lexical terms were all stopwords or non-indexed
        # script, but semantic or graph retrieval found hits: clear the uniform
        # unqueried lexical score of 1 so only genuine hits (and pins) pass
        # overlaps(), and do not mark the turn as unqueried.
        scores = [0] * len(candidates)
        unstemmed = [False] * len(candidates)
        unstemmed_somewhere = False

    def lexical_overlaps(index: int) -> bool:
        return scores[index] > 0 and (unstemmed[index] or unstemmed_somewhere)

    def overlaps(index: int) -> bool:
        return lexical_overlaps(index) or semantic_match(index) or graph_match(index)

    # No query, or one with no indexable terms ("야", an empty turn), scores
    # every record 1 above, so it serves the whole active and reference set
    # unranked: tool recall cuts it to pins, the live turn withholds it.
    # A non-empty query rescued by semantic or graph retrieval counts as queried.
    unqueried = raw_unqueried and not any_semantic_match and not any_graph_match
    graph_rescued_ids: set[str] = set()

    for value in steps:
        if isinstance(value, dict):
            ordered_exclusions.append(value)
            continue
        record, evaluation, staleness, attention_tier, inspection_only = candidates[value]
        score = scores[value]
        record_id = str(record.get("record_id", ""))
        if value in replaced_by:
            if guarded_holders and (_subject_group(record), replaced_by[value]) in guarded_holders:
                ordered_exclusions.append(exclusion_row(
                    record, evaluation, staleness=staleness, reason="subject_review_missing",
                ))
                continue
            exclusion = exclusion_row(record, evaluation, staleness=staleness, reason="superseded_by_subject")
            exclusion["superseded_by"] = _redacted_metadata_label(replaced_by[value])
            exclusion["subject"] = record_subject(record)
            ordered_exclusions.append(exclusion)
            continue
        if value in outside:
            ordered_exclusions.append(exclusion_row(record, evaluation, staleness=staleness, reason="outside_approval_period"))
            continue
        if inspection_only:
            if not query or overlaps(value) or record_id in pins:
                if query and graph_match(value) and not lexical_overlaps(value) and not semantic_match(value) and record_id not in pins:
                    graph_rescued_ids.add(record_id)
                    score = max(
                        score,
                        _GRAPH_DIRECT_RESCUE_SCORE if resolved_graph_hops[record_id] == 0 else _GRAPH_HOP1_RESCUE_SCORE,
                    )
                included.append(_rank_item(value, candidates[value], score))
                continue
            ordered_exclusions.append(exclusion_row(record, evaluation, staleness=staleness))
            continue
        # A pinned anchor is always in context: it skips only the
        # no_query_overlap cut, never an eligibility check above.
        if not query_fallback and unqueried and not semantic_match(value) and not graph_match(value) and record_id not in pins:
            ordered_exclusions.append(exclusion_row(record, evaluation, staleness=staleness, reason="no_query_overlap"))
            continue
        if query and not overlaps(value) and record_id not in pins:
            if common_only[value]:
                # It met the query only on words most candidates hold
                # (`_store_common_terms`): named apart, and never readmitted.
                ordered_exclusions.append(exclusion_row(record, evaluation, staleness=staleness, reason="common_terms_only"))
                common_terms_only_excluded = True
                continue
            if query_fallback and attention_tier == "active":
                # Preserve exclusion order without materializing a full audit
                # row that the active-tier fallback would immediately discard.
                no_overlap_active.append(value)
                ordered_exclusions.append(value)
            else:
                ordered_exclusions.append(exclusion_row(record, evaluation, staleness=staleness, reason="no_query_overlap"))
            continue
        if query and graph_match(value) and not lexical_overlaps(value) and not semantic_match(value) and record_id not in pins:
            graph_rescued_ids.add(record_id)
            score = max(
                score,
                _GRAPH_DIRECT_RESCUE_SCORE if resolved_graph_hops[record_id] == 0 else _GRAPH_HOP1_RESCUE_SCORE,
            )
        included.append(_rank_item(value, candidates[value], score))
    # A chat message that shares no token with any record used to hand the
    # model an empty pack while approved active memories sat in the store,
    # every such turn. When the query matched nothing at all -- no pin, no
    # overlap -- the active tier is served as an unqueried pack would serve
    # it, and the pack says so. Reference stays keyword-gated and archive
    # stays explicit, and any overlap at all (a partial match) means the
    # query did its job, so nothing is re-admitted then. Overlap only on
    # store-common words (`common_terms_only`) is not a match, and it does not
    # fall back either: the query did meet the store, and the fallback would
    # serve the records that do not even share the common word. That holds
    # only when some live record shares an unstemmed query token; without one
    # the common-word hits are stemmed-only too, the query met the store only
    # through a suffix rule, and it falls back as above (the common-only
    # records still stay out). With nothing included, `common_overlap` equals
    # `unstemmed_somewhere`: a live record that shares an unstemmed query token
    # and was not included can only be common-only; the first conjunct names
    # that reason. A query with no indexable tokens never reaches here: it
    # already scores every record 1. A record that met the query only through
    # stemming is readmitted with its score, so it leads the fallback pack;
    # every other one scores 1.
    fallback_served: dict[str, object] | None = None
    common_overlap = common_terms_only_excluded and unstemmed_somewhere
    if query_fallback and query and not period and not included and no_overlap_active and not common_overlap:
        included = [
            _rank_item(index, candidates[index], max(scores[index], 1))
            for index in no_overlap_active
        ]
        fallback_served = {"mode": "active_tier", "reason": "no_query_overlap", "readmitted_count": len(included)}
    # An integer is an active candidate awaiting the fallback decision.
    # Preserve store order even when these are mixed with stale exclusions.
    excluded: list[dict[str, object]] = []
    for entry in ordered_exclusions:
        if isinstance(entry, dict):
            excluded.append(entry)
        elif not fallback_served:
            record, evaluation, staleness, _, _ = candidates[entry]
            excluded.append(exclusion_row(record, evaluation, staleness=staleness, reason="no_query_overlap"))
    included, duplicates = _collapse_duplicate_summaries(
        included, candidates, pins=pins, index_terms=_replay_memo.terms if _replay_memo is not None else None,
    )
    excluded.extend(duplicates)
    # A pack the query did not answer (the active-tier fallback, or no query
    # terms at all) is one a live turn withholds rather than shows; the
    # conversation's held records leave it only after the budget cut, so a
    # held record never pulls a further one into the list.
    unanswered = bool(fallback_served) or unqueried

    def without_held(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Drop what the conversation holds: shown at this revision, or withheld by an unanswered pack."""
        fresh: list[dict[str, Any]] = []
        for item in items:
            record_id = str(item.get("record_id", ""))
            candidate = candidates[item["index"]]
            held = (session_served or {}).get(record_id)
            revision = recall_revision(candidate[0]) if held else ""
            if held == revision:
                excluded.append(exclusion_row(candidate[0], candidate[1], staleness=candidate[2], reason="served_this_session"))
                continue
            if unanswered and held == f"listed:{revision}" and record_id not in pins:
                excluded.append(exclusion_row(candidate[0], candidate[1], staleness=candidate[2], reason="listed_this_session"))
                continue
            fresh.append(item)
        return fresh

    if session_served and not unanswered:
        # After the fallback and the duplicate collapse decided what this
        # query answers, so a record the conversation already holds is not
        # replaced by an unrelated one, and before the budget cut, so the
        # slot goes to the next record the query answers.
        included = without_held(included)
    recency_weight = 2.0 if query_intent == "temporal" else _RECALL_RRF_WEIGHTS["recency"]
    lexical_coverage_by_id = {str(candidate[0].get("record_id", "")): coverage[index] for index, candidate in enumerate(candidates)}
    _attach_recall_ranking(
        included,
        usage,
        pins=pins,
        now=now,
        recency_weight=recency_weight,
        temporal=query_intent == "temporal",
        coverage=lexical_coverage_by_id,
    )
    hybrid_active = bool(resolved_semantic) and any(
        resolved_semantic.get(str(item.get("record_id", "")), -1.0) >= semantic_threshold
        for item in included
    )
    if hybrid_active:
        _apply_hybrid_rrf_ranking(
            included,
            lexical_coverage=lexical_coverage_by_id,
            lexical_scores={str(candidate[0].get("record_id", "")): scores[index] for index, candidate in enumerate(candidates)},
            semantic_scores=resolved_semantic,
            semantic_threshold=semantic_threshold,
            recency_weight=recency_weight,
            temporal=query_intent == "temporal",
        )
    graph_expansion_active = bool(graph_rescued_ids) and any(
        str(item.get("record_id", "")) in graph_rescued_ids for item in included
    )
    if graph_expansion_active:
        for item in included:
            rid = str(item.get("record_id", ""))
            ranking = item.get("ranking")
            if rid in resolved_graph_hops and isinstance(ranking, dict):
                ranking["graph_hop"] = resolved_graph_hops[rid]
                if rid in graph_rescued_ids:
                    ranking["graph_rescued"] = True
    # Pinned anchors lead, then attention tier, then relevance; the decayed
    # fused score orders records only within an equal relevance rank. A weaker
    # keyword match can therefore never displace a stronger unpinned one of
    # the same tier -- including across the budget cut below -- while recency,
    # delivery usage, and age tier decide ties and unqueried packs. Attention
    # sits above relevance on purpose: that is what "build recall packs from
    # active records first" means, and it is the one place the tier acts.
    # Pins take priority within the budget but never own it outright: at most
    # limit-1 pinned slots lead the pack (minimum one), and further pins
    # compete as normal records, so a fully-used pin budget cannot blank
    # query-driven recall.
    def ranked_key(item: dict[str, Any]) -> tuple[int, int, int, str]:
        # Every item here has the typed ranking just produced above.
        rank = item["ranking"]
        return rank["attention_rank"], rank["relevance_rank"], -rank["decayed_score_micro"], item["record_id"]

    if pins:
        pinned = sorted((item for item in included if item["ranking"]["pinned"]), key=ranked_key)
        privileged_pins = {item["record_id"] for item in pinned[:max(limit - 1, 1)]}
        included.sort(key=lambda item: (item["record_id"] not in privileged_pins, *ranked_key(item)))
    else:
        included.sort(key=ranked_key)
    # Budget cut follows the priority ladder above: once either budget is
    # crossed, everything after that point is cut, so a lower-priority record
    # never displaces a higher-priority one. Cut records are recorded as
    # over_budget rather than dropped silently -- the pack must be able to say
    # "this is not everything".
    kept: list[dict[str, Any]] = []
    kept_tags: list[tuple[set[str], str]] = []
    kept_chars = 0
    budget_exhausted = False
    for item in included:
        summary_chars = len(str(item.get("summary", "")))
        if not budget_exhausted:
            over_records = len(kept) >= max(limit, 0)
            over_chars = max_chars is not None and kept_chars + summary_chars > max_chars
            budget_exhausted = over_records or over_chars
        if budget_exhausted:
            record, evaluation, staleness, _, _ = candidates[item["index"]]
            entry = exclusion_row(record, evaluation, staleness=staleness, reason="over_budget")
            # A cut record that shares a tag with a KEPT record may be the
            # other side of a same-topic disagreement; without this hint the
            # surviving record silently "wins" until curation runs. The hint
            # names the sibling only -- it never re-adds the record past the
            # budget and never guesses which side is right.
            if _live_receipt and not inspection:
                excluded.append(entry)
                continue
            cut_tags = _normalize_tags(record.get("tags", []))
            for tags, sibling in kept_tags:
                if not tags.isdisjoint(cut_tags):
                    entry["sibling_included"] = sibling
                    break
            excluded.append(entry)
            continue
        kept.append(item)
        record = candidates[item["index"]][0]
        kept_tags.append((set(_normalize_tags(record.get("tags", []))), str(item["record_id"])))
        kept_chars += summary_chars
    if session_served and unanswered:
        kept = without_held(kept)
    # Only the kept prefix needs a full record projection. Discard the ranking
    # rows (and their private indexes) before returning the public pack.
    included = []
    for item in kept:
        record, evaluation, staleness, tier, _ = candidates[item["index"]]
        delivered = _recall_item(record, score=item["score"], staleness=staleness, evaluation=evaluation, attention_tier=tier)
        delivered["ranking"] = item["ranking"]
        included.append(delivered)
    pack = {
        "schema_version": PROJECT_MEMORY_RECALL_PACK_SCHEMA_VERSION,
        "enabled": True,
        "executor_target": executor_target,
        "session_id": session_id,
        "task_ref": task_ref,
        "policy": recall_pack_policy(policy),
        "scope": _scope(scope_kind or "project", scope_ref or "default"),
        "perspective": {"observer": observer or "", "observed": observed or ""},
        "query_intent": query_intent,
        # Present only when the active-tier fallback served this pack, so a
        # pack the query answered stays byte-identical to before it existed.
        **({"query_fallback": fallback_served} if fallback_served else {}),
        "included_records": included,
        "excluded_records": excluded,
        "freshness_warnings": _freshness_warnings(included, excluded),
        "attention": _attention_disclosure(included, archived_excluded, include_archived=include_archived),
        "record_count": len(included),
        # One count per pack, never a banner per record: the cost of carrying
        # open questions is visible without drowning the records themselves.
        "unresolved_delivered": sum(1 for item in included if str(item.get("resolution", "")) == "open"),
        "truncated": budget_exhausted,
        "redaction_policy": "metadata_only",
        "claim_boundary": (
            "Memory recall packs contain reviewed OMH project summaries only; "
            "they are prepared context, not execution, review, CI, merge, or Hermes internal-memory evidence."
        ),
    }

    audience_digest = hashlib.sha256("".join(sorted(audience_digests)).encode("utf-8")).hexdigest()
    return _selection_result(
        pack,
        scopes,
        scope_status,
        hidden_exclusions,
        limit=limit,
        max_chars=max_chars,
        inspection=inspection,
        include_stale=include_stale,
        include_archived=include_archived,
        principal_decision={
            **principal_metadata,
            "allowed_count": allowed_identity_count,
            "denied_count": sum(principal_counts.values()) - allowed_identity_count,
            "reason_counts": dict(sorted(principal_counts.items())),
        },
        audience_digest=audience_digest,
        query_fallback=query_fallback,
        hybrid_semantic=hybrid_active,
        graph_expansion=graph_expansion_active,
    )
