"""Shared recall projections, freshness and ranking signals (stdlib only).

Extracted from the control-plane facade. No store mutation or host imports.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from functools import lru_cache
from itertools import chain
import hashlib
import marshal
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from operator import itemgetter
from pathlib import Path
from typing import Any, NamedTuple

from ._memory_bilingual import unique_bilingual_topic
from .hermes_memory import classify_record_expiry as _classify_record_expiry
from .memory_governance import (
    MEMORY_SCOPE_SCHEMA_VERSION as _V2_MEMORY_SCOPE_SCHEMA_VERSION,
    PROJECT_MEMORY_RECORD_SCHEMA_VERSION as _V2_PROJECT_MEMORY_RECORD_SCHEMA_VERSION,
    contains_credential_like_material,
    stable_artifact_identity,
)
from .iso_datetime import strict_fromisoformat

PROJECT_MEMORY_RECALL_PACK_SCHEMA_VERSION = "project_memory_recall_pack/v1"

_SAFE_TAG = re.compile(r"^[\w.:/-]{1,120}$", re.UNICODE)

_ADMISSION_VERACITY_WEIGHT_PCT = {"approved_manual": 100, "approved_auto_safe": 90}

_ADMISSION_VERACITY_DEFAULT_PCT = 90

_TEMPORAL_QUERY_CUES = frozenset({"yesterday", "today", "recent", "recently", "ago"})

_TEMPORAL_QUERY_PHRASES = ("most recent", "right now", "as of now", "last week", "last month", "this month", "up to date")

# Korean / Japanese / Chinese unambiguous temporal query cues. Korean single-word
# cues anchor at the start of a Hangul run so attached particles/endings match
# ("최근에", "지난주에", "변경된") without mid-word collisions; Japanese and
# Chinese cues match directly because those scripts do not separate words with spaces.
_KOREAN_TEMPORAL_QUERY_CUES = (
    "어제", "오늘", "최근", "지난주", "이번주", "지난달", "이번달", "방금", "아까",
    "최신", "마지막", "변경된",
)
_KOREAN_TEMPORAL_QUERY_PHRASES = ("며칠 전", "얼마 전", "지난 주", "이번 주", "지난 달", "이번 달")
_KOREAN_TEMPORAL_CUE_RE = re.compile(
    r"(?:^|[^가-힣])(?:"
    + "|".join(_KOREAN_TEMPORAL_QUERY_CUES)
    + r"|언제(?![나든])|바뀐(?!다))"
)
_CJK_TEMPORAL_QUERY_CUES = (
    # Japanese
    "昨日", "今日", "最近", "先週", "今週", "最新", "変更された",
    # Chinese
    "昨天", "今天", "上周", "本周", "什么时候", "刚才",
)
_JAPANESE_ITSU_RE = re.compile(r"(?<![こあそどいおもつ落追思])いつ(?![もでかまつくけ])")

_AGE_TIER_BOUNDS_DAYS = (30, 180)

_AGE_TIER_WEIGHTS = (1.0, 0.5, 0.25)

_MEMORY_PINS_LIMIT = 12

MEMORY_ATTENTION_TIERS = ("active", "reference", "archive")

DEFAULT_MEMORY_ATTENTION_TIER = "active"

_MEMORY_ATTENTION_RANK = {"active": 0, "reference": 1, "archive": 2}

_DEFAULT_PERSPECTIVE_OBSERVER = "hermes"

_RECALL_RRF_K = 60

_RECALL_RRF_WEIGHTS = {"relevance": 2.0, "recency": 1.0, "usage": 1.0}

# Relevance within one query-term coverage: BM25F term-frequency saturation and
# length normalization (the Okapi defaults k1 and b) with no idf, over three
# fields: the summary, the tags, and the record type. A summary hit is the unit.
# A tag is a label the captor chose for the topic, so a tag hit weighs twice
# that; the record type is a category word and weighs like one summary word.
# Scores are stored as integer thousandths so ties are exact and survive JSON.
_RECALL_BM25_K1 = 1.2

_RECALL_BM25_B = 0.75

_RECALL_BM25_TAG_WEIGHT = 2.0

_RECALL_BM25_RECORD_TYPE_WEIGHT = 1.0

_RECALL_SCORE_SCALE = 1000

# A query term that more than half of the records a selection could serve
# hold (its live, distinct candidates) is store-common (`_store_common_terms`):
# it never makes a record match on its own. The rule needs at least this many
# of them; with fewer, a majority is three records or fewer. The share is a
# strict majority: a term held by exactly half is not common.
_RECALL_COMMON_TERM_MIN_CANDIDATES = 5

_RECALL_COMMON_TERM_SHARE_PCT = 50

# A temporal query ranks relevance in this many bands below the best score
# (see `_attach_recall_ranking`), so recency can order comparable matches.
_TEMPORAL_RELEVANCE_BANDS = 4

# A model-declared subject: a short slug naming what a fact is about
# (`deploy-branch`, `reply-language`), so two records stating different values
# of one thing are recognized by a field, never by reading their text.
MEMORY_SUBJECT_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")

# Optional spatial hierarchy slugs (`wing` = top-level project/person/domain,
# `room` = sub-topic/module). Strictly bounded lowercase slugs with no path
# traversal, trailing dots, index.md collision, or Windows reserved device
# stems, so they serve both recall filtering and Obsidian wiki paths safely.
MEMORY_SPATIAL_SLUG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,47}$")
WINDOWS_RESERVED_DEVICE_STEMS = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{n}" for n in range(1, 10)),
        *(f"lpt{n}" for n in range(1, 10)),
    }
)
_RESERVED_SPATIAL_SLUGS = frozenset({"index", "index.md"})

_SOURCE_EVIDENCE_MAX_BYTES = 4 * 1024 * 1024

_FRESHNESS_WARNING_LIMIT = 12

_FRESHNESS_NEXT_ACTION = (
    "Confirm, replace, or retire this record before it steers the plan; "
    "`omh memory confirm <record-id>` resets its review deadline."
)

_REVIEW_DUE_SOON_DAYS = 14

_DUE_SOON_NEXT_ACTION = (
    "Run `omh memory confirm <record-id>` (or correct/retire it) before the deadline passes; "
    "until then the record still recalls normally."
)

_EXPIRES_SOON_DAYS = 14

_EXPIRES_SOON_NEXT_ACTION = (
    "Its retention TTL is about to end and confirmation cannot extend a TTL: "
    "re-capture it (`omh memory capture --ttl-days N ...`) or correct it to keep the content, or let it expire."
)

# An open record is a question, not a fact. Past its review deadline it is
# still delivered, so the notice is advisory, and every answer is one of the
# three verbs -- the reminder never resolves anything by itself.
_UNRESOLVED_OPEN_NEXT_ACTION = (
    "Answer it: `omh memory confirm <record-id>` (resolved), `omh memory keep-open <record-id>` "
    "(still open), or `omh memory retire <record-id>` (drop it). Until then it is delivered as open, never as settled."
)

_ADVISORY_NEXT_ACTIONS = {
    "review_due_soon": _DUE_SOON_NEXT_ACTION,
    "expires_soon": _EXPIRES_SOON_NEXT_ACTION,
    "unresolved_open": _UNRESOLVED_OPEN_NEXT_ACTION,
}

_FRESHNESS_REASON_TEXT = {
    "review_due_soon": "Its revalidation deadline is approaching; unconfirmed, it will leave default recall packs then.",
    "expires_soon": "Its retention TTL is approaching; once it expires the record leaves recall entirely.",
    "stale_review_required": "Its revalidation deadline passed, so nobody has confirmed the record since then.",
    "source_changed": "The local source it cites changed after the record was approved.",
    "source_unverifiable": "The local source it cites cannot be read now, so its freshness is unobservable.",
    "superseded": "A newer revision supersedes this record.",
    "expired_standard": "Its retention deadline passed.",
    "expired_volatile": "Its retention deadline passed.",
    "expired_durable": "Its retention deadline passed.",
    "unresolved_open": "It is marked unresolved and its review deadline passed; it is delivered as an open question, never read as decided.",
    "unresolved_expired": "It was marked unresolved and stayed open past the open ceiling, so the question died unanswered; the record is expired.",
    "freshness_unconfirmed": "Its freshness could not be confirmed from stored metadata and local source evidence.",
}

ADVISORY_FRESHNESS_REASONS = frozenset({"review_due_soon", "expires_soon", "unresolved_open"})

# Notice windows and ask cadences are bounded at a year: accepting the
# 100-year retention ceiling would let one config typo turn a notice into a
# permanent banner. The open ceiling is a retention bound, so it keeps the
# retention maximum.
_MEMORY_CADENCE_MAX = {"due_soon_days": 365, "open_ask_days": 365}

def _cadence_value(policy: dict[str, object], key: str) -> int | None:
    """One validated cadence day-count from a policy mapping, or None."""
    value = policy.get(key)
    maximum = _MEMORY_CADENCE_MAX.get(key, MAX_RETENTION_DAYS)
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= maximum:
        return value
    return None

def _ranking_field(item: dict[str, object], key: str) -> int:
    ranking = item.get("ranking")
    value = ranking.get(key, 0) if isinstance(ranking, dict) else 0
    return value if isinstance(value, int) and not isinstance(value, bool) else 0

def _ranking_flag(item: dict[str, object], key: str) -> bool:
    ranking = item.get("ranking")
    return bool(ranking.get(key, False)) if isinstance(ranking, dict) else False

def _competition_ranks(items: list[dict[str, object]], value_fn: Any) -> dict[str, int]:
    """1-based competition ranks, best first; equal values share a rank."""
    # Keep the key that determined each position for the tie check below.
    ordered = [(value_fn(item), str(item.get("record_id", ""))) for item in items]
    ordered.sort(key=itemgetter(1))
    ordered.sort(key=itemgetter(0), reverse=True)
    ranks: dict[str, int] = {}
    previous_value: object = object()
    previous_rank = 1
    for position, (value, record_id) in enumerate(ordered, start=1):
        if value != previous_value:
            previous_rank = position
            previous_value = value
        ranks[record_id] = previous_rank
    return ranks

def _attach_recall_ranking(
    items: list[dict[str, object]],
    usage: Mapping[str, Mapping[str, object]],
    *,
    pins: set[str] | None = None,
    now: datetime | None = None,
    recency_weight: float | None = None,
    temporal: bool = False,
    coverage: Mapping[str, int] | None = None,
) -> None:
    """Fuse relevance, recency, and delivery usage into one recall order.

    Without a query every relevance score ties at 1, so recency and usage
    decide the order instead of the record-id accident the pure keyword sort
    fell back to. Recency ranks on the approved_at instant, sharing a rank
    across timezone spellings. Unknown instants rank oldest. The fused
    score is then degraded by age tier so old records reorder below young
    peers of equal relevance.

    A temporal query ranks relevance on bands rather than raw scores: records
    within the same `_TEMPORAL_RELEVANCE_BANDS`-th of the best score share a
    relevance rank, so recency (weighted up for that query) decides among
    them. Score thousandths are nearly a total order, so without the bands
    "what did we decide recently about deploy windows" served the older
    decision first because it happened to repeat "deploy".
    """
    if not items:
        return
    pins = pins or set()
    now = now if now is not None else datetime.now(timezone.utc)
    recency_weight = recency_weight if recency_weight is not None else _RECALL_RRF_WEIGHTS["recency"]
    def _times_recalled(item: dict[str, object]) -> int:
        entry = usage.get(str(item.get("record_id", "")))
        times = entry.get("times_recalled", 0) if entry is not None else 0
        return times if isinstance(times, int) and not isinstance(times, bool) else 0

    def _score(item: dict[str, object]) -> int:
        value = item.get("score", 0)
        return value if isinstance(value, int) and not isinstance(value, bool) else 0

    covered = coverage or {}

    def _coverage(item: dict[str, object]) -> int:
        return int(covered.get(str(item.get("record_id", "")), 0))

    # A broad query can leave an entire import tied. Each rank then starts
    # at one, even for temporal queries. Rank a single representative only
    # if every other input to the projection matches too.
    tied = None
    if len(items) > 1 and not usage and not pins:
        def inputs(item: dict[str, object]) -> tuple[int, int, str, str, str]:
            return (
                _score(item), _coverage(item), str(item.get("approved_at") or ""),
                str(item.get("admission_mode", "")), str(item.get("attention_tier", "")),
            )

        first = inputs(items[0])
        if all(inputs(item) == first for item in items):
            tied, items = items, items[:1]

    # Coverage leads, the score orders within it (`MemoryRelevance`). For a
    # temporal query the score is banded against the best score of the same
    # coverage; higher is better for the ranker, so the band is negated.
    best_by_coverage: dict[int, int] = {}
    if temporal:
        for item in items:
            key = _coverage(item)
            best_by_coverage[key] = max(best_by_coverage.get(key, 0), _score(item))

    def _relevance_key(item: dict[str, object]) -> tuple[int, int]:
        key, score = _coverage(item), _score(item)
        best = best_by_coverage.get(key, 0)
        if best > 0:
            return key, -(((best - score) * _TEMPORAL_RELEVANCE_BANDS) // best)
        return key, score

    # Many rows in a bulk import share a timestamp. Keep this local to
    # the call, including the unknown timestamp sentinel.
    @lru_cache(maxsize=128)
    def approval(stamp: str) -> tuple[bool, datetime | None]:
        return _approval_order({"approved_at": stamp})

    relevance = _competition_ranks(items, _relevance_key)
    approvals = {str(item.get("record_id", "")): approval(str(item.get("approved_at") or "")) for item in items}
    # A single distinct timestamp makes every record rank first, even
    # when all dates are missing. Different spellings still use the
    # instant-based ordering below.
    recency = {} if approval.cache_info().misses == 1 else _competition_ranks(
        items, lambda item: approvals[str(item.get("record_id", ""))],
    )

    def usage_signal(item: dict[str, object]) -> int:
        bucket = _usage_bucket(_times_recalled(item))
        if not bucket:
            return 0
        # A once-popular fact should not keep a permanent advantage.
        # Keep the raw count for provenance and never infer missing dates.
        last = usage[str(item.get("record_id", ""))].get("last_recalled_at")
        age = _age_tier_at(_parse_utc_naive_as_utc(last) if isinstance(last, str) else None, now=now)
        return 0 if age == 2 else max(0, bucket - age)

    usage_ranks = _competition_ranks(items, usage_signal) if usage else {}

    def ranking(
        relevance_rank: int, recency_rank: int, usage_rank: int, approved: datetime | None,
        mode: str, attention: str, times: int, pinned: bool, coverage: int,
    ) -> dict[str, int | bool]:
        fused = (
            _RECALL_RRF_WEIGHTS["relevance"] / (_RECALL_RRF_K + relevance_rank)
            + recency_weight / (_RECALL_RRF_K + recency_rank)
            + _RECALL_RRF_WEIGHTS["usage"] / (_RECALL_RRF_K + usage_rank)
        )
        tier = _age_tier_at(approved, now=now)
        veracity_pct = _ADMISSION_VERACITY_WEIGHT_PCT.get(mode, _ADMISSION_VERACITY_DEFAULT_PCT)
        # The attention rank is an ordering key, not a score input: it never
        # touches the fused score, so a tier change reorders records without
        # rewriting the relevance/recency/usage evidence that explains them.
        attention_rank = _MEMORY_ATTENTION_RANK.get(
            attention or DEFAULT_MEMORY_ATTENTION_TIER,
            _MEMORY_ATTENTION_RANK[DEFAULT_MEMORY_ATTENTION_TIER],
        )
        return {
            # rrf_score_micro is undecayed rank fusion under THIS pack's
            # weights (a temporal query raises the recency weight, so scores
            # compare within a pack, not across packs); age decay and
            # veracity land in decayed_score_micro, which is what the sort
            # uses.
            "rrf_score_micro": round(fused * 1_000_000),
            "decayed_score_micro": round(fused * _AGE_TIER_WEIGHTS[tier] * (veracity_pct / 100) * 1_000_000),
            "relevance_rank": relevance_rank,
            "recency_rank": recency_rank,
            "usage_rank": usage_rank,
            "times_recalled": times,
            "age_tier": tier,
            "attention_rank": attention_rank,
            "pinned": pinned,
            "veracity_weight_pct": veracity_pct,
            "coverage": coverage,
        }

    # Bulk imports often tie across all three ranks. Only memoize inside
    # this selection, where the clock and weights are fixed. Distinct
    # approval times imply distinct recency ranks, so avoid caching a
    # mostly unique store. Later hybrid and graph passes mutate each row.
    reuse = approval.cache_info().hits > len(items) // 2
    project = lru_cache(maxsize=128)(ranking) if reuse else ranking
    for item in items:
        record_id = str(item.get("record_id", ""))
        row = project(
            relevance[record_id], recency.get(record_id, 1), usage_ranks.get(record_id, 1),
            approvals[record_id][1], str(item.get("admission_mode", "")), str(item.get("attention_tier", "")),
            _times_recalled(item) if usage else 0, record_id in pins, int(covered.get(record_id, 0)),
        )
        item["ranking"] = row.copy() if reuse else row
    if tied is not None:
        for item in tied[1:]:
            item["ranking"] = items[0]["ranking"].copy()

def _usage_bucket(times_recalled: int) -> int:
    """Saturating ordinal for the usage signal: 0, 1-2, 3-9, 10+.

    Raw counts self-reinforce -- every delivery improves the rank that earns
    the next delivery -- so the signal saturates instead of compounding.
    """
    if times_recalled >= 10:
        return 3
    if times_recalled >= 3:
        return 2
    if times_recalled >= 1:
        return 1
    return 0

# A date in a question usually refers to an event, not the approval
# timestamp. Filter on that timestamp only when explicitly requested.
_PERIOD = re.compile(
    r"\b(?:today|yesterday|(?:this|last)\s+month)\b|(?<![가-힣])(?:어제|오늘|(?:지난|이번)\s*달)(?:에)?(?=\s|$)"
)
_APPROVED = re.compile(
    r"\bapproved\s+(?:today|yesterday|(?:this|last)\s+month)\b"
    r"|(?<![가-힣])(?:어제|오늘|(?:지난|이번)\s*달)(?:에)?\s+승인(?:한|된)(?=\s|$)"
)
_NON_LITERAL = re.compile(
    r"""[`'"“”‘’/]|\b(?:not|never|except|excluding|before|after|since|or|until|older|newer|earlier|later|through|if|unless|whether)\b"""
    r"|말고|제외|이전|이후|아닌|부터|까지|또는|빼고|아니|않은|말구|만약|라면|다면"
)


def approval_period(query: str, now: datetime) -> tuple[str, int, str] | None:
    """An unambiguous UTC day or month, and the remaining lexical query."""
    original = unicodedata.normalize("NFC", query)
    text = original.lower()
    cue = _APPROVED.search(text)
    if not cue or len(text) != len(original) or _NON_LITERAL.search(text):
        return None
    periods = _PERIOD.findall(text)
    if len(periods) != 1:
        return None
    period = "".join(periods[0].split()).removesuffix("에")
    today = now.astimezone(timezone.utc) if now.tzinfo else now
    terms = original[:cue.start()] + " " + original[cue.end():]
    if period in {"yesterday", "today", "어제", "오늘"}:
        return ("day", today.toordinal() - int(period in {"yesterday", "어제"}), terms)
    return ("month", today.year * 12 + today.month - int(period in {"lastmonth", "지난달"}), terms)


def in_approval_period(record: Mapping[str, object], period: tuple[str, int, str]) -> bool:
    stamp = _approval_order(record)[1]
    if stamp is None:
        return False
    return (stamp.toordinal() if period[0] == "day" else stamp.year * 12 + stamp.month) == period[1]


def _recall_query_intent(query: str) -> str:
    """Return "temporal" for an unambiguous time cue, else "default".

    English token cues use the recall tokenizer, so matching is exact token
    overlap, never substring guessing ("nowhere" and "knownHosts" stay default).
    English phrase cues match on whitespace-normalized lowercase text.
    Korean, Japanese, and Chinese temporal cues match on NFC-normalized text
    with Hangul run-start guards for Korean and non-demonstrative guards for
    Japanese ``いつ``.
    """
    if not query.strip():
        return "default"
    if _memory_tokens(query) & _TEMPORAL_QUERY_CUES:
        return "temporal"
    nfc = unicodedata.normalize("NFC", query)
    normalized = f" {' '.join(nfc.lower().split())} "
    if any(f" {phrase} " in normalized for phrase in _TEMPORAL_QUERY_PHRASES):
        return "temporal"
    if _KOREAN_TEMPORAL_CUE_RE.search(nfc):
        return "temporal"
    if any(phrase in normalized for phrase in _KOREAN_TEMPORAL_QUERY_PHRASES):
        return "temporal"
    if any(cue in nfc for cue in _CJK_TEMPORAL_QUERY_CUES) or _JAPANESE_ITSU_RE.search(nfc):
        return "temporal"
    return "default"

def _resolve_query_intent(query: str, supplied: str | None) -> str:
    """The caller's stated intent when there is one, else the cue detector.

    The caller can always state ``temporal`` or ``default`` explicitly (e.g.
    for languages beyond the built-in English/CJK cue set, or to override a
    cue when recency is not the point).

    An unrecognized value is refused rather than ignored. A caller that
    misspells its intent should learn that, not silently get the default.
    """
    if supplied is None:
        return _recall_query_intent(query)
    normalized = str(supplied).strip().lower()
    if normalized in {"", "auto"}:
        return _recall_query_intent(query)
    if normalized not in {"default", "temporal"}:
        raise ValueError("query_intent must be one of auto, default, temporal")
    return normalized

def normalize_memory_attention_tier(value: Any) -> str:
    """The one place a tier name is accepted. An unknown tier is refused.

    Failing loudly here is deliberate: silently coercing an unrecognized tier
    to ``active`` would quietly undo an operator's archive request.
    """
    tier = str(value or "").strip().lower()
    if tier not in MEMORY_ATTENTION_TIERS:
        raise ValueError(f"unsupported memory attention tier: {value!r}; use one of {', '.join(MEMORY_ATTENTION_TIERS)}")
    return tier

def record_attention_tier(record: dict[str, Any]) -> str:
    """A stored record's attention tier; anything unreadable reads as active.

    Absence is the normal case for every record approved before tiers existed,
    and a corrupt tier value is indistinguishable from absence here. Defaulting
    to ``active`` is safe because attention is not a trust gate: expiry, scope,
    perspective, and review eligibility still decide what may be recalled.
    """
    attention = record.get("attention")
    tier = str(attention.get("tier", "")) if isinstance(attention, dict) else ""
    return tier if tier in MEMORY_ATTENTION_TIERS else DEFAULT_MEMORY_ATTENTION_TIER

def _record_attention_tier(record: dict[str, Any], *, override: dict[str, str] | None = None) -> str:
    """Stored tier, or the previewed tier when this pack is a projection.

    The override exists so a preview and the pack built after apply run the
    exact same ranking code on the exact same inputs. Recomputing the order a
    second way would make "what will remain in the working context" a guess.
    """
    if override:
        candidate = override.get(str(record.get("record_id", "")))
        if candidate is not None:
            return normalize_memory_attention_tier(candidate)
    return record_attention_tier(record)

def _attention_disclosure(
    included: list[dict[str, object]],
    archived_excluded: int,
    *,
    include_archived: bool,
) -> dict[str, object]:
    """Say out loud which tiers this pack is made of.

    The issue asks recall to disclose when reference records are included, and
    the same sentence is the only honest way to report an archived record that
    was held back: a smaller pack with no explanation is the failure this
    replaces.
    """
    counts = dict.fromkeys(MEMORY_ATTENTION_TIERS, 0)
    for item in included:
        tier = str(item.get("attention_tier", "")) or DEFAULT_MEMORY_ATTENTION_TIER
        counts[tier if tier in counts else DEFAULT_MEMORY_ATTENTION_TIER] += 1
    parts: list[str] = []
    if not included:
        parts.append("No reviewed records are in the working context.")
    else:
        parts.append(f"{counts['active']} active record(s) lead this working context.")
    if counts["reference"]:
        parts.append(f"{counts['reference']} reference-tier record(s) are included behind them.")
    if counts["archive"]:
        parts.append(f"{counts['archive']} archived record(s) are included because this query asked for the archive.")
    if archived_excluded:
        parts.append(
            f"{archived_excluded} archived record(s) stayed out of the working context; "
            "they remain in the store and are listed as archived_tier exclusions."
        )
    return {
        "active_included": counts["active"],
        "reference_included": counts["reference"],
        "archived_included": counts["archive"],
        "archived_excluded": int(archived_excluded),
        "include_archived": bool(include_archived),
        "detail": " ".join(parts),
    }

def _age_tier(approved_at: str, *, now: datetime) -> int:
    """0 for young, 1 for aging, 2 for old; unparseable timestamps stay 0 so
    a malformed record is never silently downweighted."""
    # Naive timestamps read as UTC, matching the expiry classifier: the
    # plain _parse_utc would read them as host-local and shift the tier by
    # up to +/-14 hours at the 30/180-day boundaries.
    return _age_tier_at(_parse_utc_naive_as_utc(str(approved_at or "")), now=now)

def _age_tier_at(approved: datetime | None, *, now: datetime) -> int:
    if approved is None:
        return 0
    age_days = max((now - approved).total_seconds(), 0.0) / 86400.0
    if age_days >= _AGE_TIER_BOUNDS_DAYS[1]:
        return 2
    if age_days >= _AGE_TIER_BOUNDS_DAYS[0]:
        return 1
    return 0

def _perspective_projection(value: Any) -> dict[str, str]:
    """Projection of a stored perspective; {} when there is nothing observed.

    An empty observed actor is not a perspective -- the lens ignores it -- so
    projecting it would advertise scoping the filter does not apply.
    """
    perspective = value if isinstance(value, dict) else {}
    observed = str(perspective.get("observed", ""))
    if not observed:
        return {}
    return {"observer": str(perspective.get("observer", "") or _DEFAULT_PERSPECTIVE_OBSERVER), "observed": observed}

def _record_perspective_matches(record: dict[str, Any], *, observer: str | None, observed: str | None) -> bool:
    """Lens semantics: unscoped records always pass; scoped need a match.

    No lens (both None) also passes scoped records -- a plain recall is an
    inspection surface and hides nothing. Filtering both ways (a lens that
    excludes unscoped records) is deliberately not offered: unscoped is the
    compatibility default, not a perspective of its own.
    """
    perspective = record.get("perspective")
    if not isinstance(perspective, dict) or not str(perspective.get("observed", "")):
        return True
    if observer is None and observed is None:
        return True
    if observer is not None and str(perspective.get("observer", "")) != observer:
        return False
    if observed is not None and str(perspective.get("observed", "")) != observed:
        return False
    return True

def recall_pack_policy(policy: Mapping[str, object]) -> dict[str, object]:
    """The memory policy as a recall pack carries it: every key but `store_dir`.

    A pack is prepared context handed to executors, and the store's absolute
    path is local machine detail no pack reader uses (runtime compaction
    already drops it). It also made legitimate packs unattachable: the attach
    scan reads a path such as ``/tmp/omh-shard-worker-1-2j7b1b0n/tmpxmoc4esc/
    fixture-checkout/.omh/memory`` as one opaque value split across path
    segments: two random directory names beside two ordinary words. Under the
    CI shard runner's temp root about one such store path in four tripped it,
    and one project kept in an agent session's scratchpad (a session UUID in
    its path) tripped it on every build.
    """
    return {key: value for key, value in policy.items() if key != "store_dir"}

def _empty_recall_pack(
    policy: dict[str, object],
    *,
    executor_target: str,
    session_id: str,
    task_ref: dict[str, object],
    scope_kind: str | None,
    scope_ref: str | None,
    reason: str,
) -> dict[str, object]:
    return {
        "schema_version": PROJECT_MEMORY_RECALL_PACK_SCHEMA_VERSION,
        "enabled": False,
        "executor_target": executor_target,
        "session_id": session_id,
        "task_ref": task_ref,
        "policy": recall_pack_policy(policy),
        "scope": _scope(scope_kind or "project", scope_ref or "default"),
        "perspective": {"observer": "", "observed": ""},
        "query_intent": "default",
        "included_records": [],
        "excluded_records": [{"record_id": "", "reason": reason, "staleness": {"state": "not_checked"}}],
        "freshness_warnings": [],
        "attention": _attention_disclosure([], 0, include_archived=False),
        "record_count": 0,
        "unresolved_delivered": 0,
        "truncated": False,
        "redaction_policy": "metadata_only",
        "claim_boundary": "Memory recall is disabled or empty; no execution, review, CI, merge, or Hermes internal-memory evidence is produced.",
    }

def _recall_item(
    record: dict[str, Any],
    *,
    score: int,
    staleness: dict[str, object],
    evaluation: dict[str, object],
    attention_tier: str = DEFAULT_MEMORY_ATTENTION_TIER,
) -> dict[str, object]:
    resolution = str(staleness.get("resolution", "") or "")
    return {
        "record_id": _redacted_metadata_label(record.get("record_id", "")),
        "record_type": _redact_admitted_text(str(record.get("record_type", ""))),
        "summary": _redact_admitted_text(str(record.get("summary", "")))[:500],
        "scope": _normalize_scope(record.get("scope", _scope("project", "default"))),
        "tags": _normalize_tags(record.get("tags", [])),
        "source": str(record.get("source", "")),
        "approved_at": _redact_admitted_text(str(record.get("approved_at", ""))),
        "staleness": _redact_nested_metadata(staleness),
        # The delivery marker every consumer of an open record must show: an
        # unresolved record is never read as decided, so the item says so
        # beside its summary rather than only inside the staleness block.
        "resolution": resolution,
        "resolution_marker": open_resolution_marker(staleness),
        "score": int(score),
        "attention_tier": attention_tier,
        "derived_from": _string_list(record.get("derived_from", [])),
        "perspective": _perspective_projection(record.get("perspective")),
        # Present only on a record that declares one, so every pack built from
        # records without a subject keeps its exact shape.
        **({"subject": subject} if (subject := record_subject(record)) else {}),
        **({"wing": wing} if (wing := record_wing(record)) else {}),
        **({"room": room} if (room := record_room(record)) else {}),
        **({"has_drawer": True} if record.get("has_drawer") is True else {}),
        **_recall_evidence_fields(evaluation),
    }

def open_resolution_marker(staleness: Mapping[str, object]) -> str:
    """``open · N days unresolved`` for an open record's verdict; "" otherwise.

    One spelling, shared by the recall pack item, the provider's rendered
    record line, and the operator surfaces, so an open record looks the same
    everywhere it is delivered.
    """
    if str(staleness.get("resolution", "") or "") != "open":
        return ""
    days = staleness.get("open_days", 0)
    days = days if isinstance(days, int) and not isinstance(days, bool) and days >= 0 else 0
    return f"open · {days} days unresolved"

def _recall_exclusion(
    record: dict[str, Any],
    evaluation: dict[str, object],
    *,
    staleness: dict[str, object],
    reason: str | None = None,
) -> dict[str, object]:
    return {
        "record_id": _redacted_metadata_label(record.get("record_id", "")),
        "reason": reason or str(evaluation["reason_code"]),
        "staleness": _redact_nested_metadata(staleness),
        **_recall_evidence_fields(evaluation),
    }

def _freshness_warnings(
    included: list[dict[str, object]],
    excluded: list[dict[str, object]],
) -> list[dict[str, object]]:
    """Name every record in this pack whose freshness is not confirmed.

    This is the surface acceptance criterion 1 asks for: before a stale,
    expired, superseded, or source-moved record can influence a plan or a
    handoff, the pack says which record it is, why revalidation is due, and
    that the operator must confirm, replace, or retire it. A held-back record
    warns exactly like a delivered one -- ``delivered`` says which happened --
    because a record silently missing from a pack is the failure this
    replaces, not the fix.

    Records excluded for reasons that are not about freshness
    (``no_query_overlap``, ``over_budget`` on a fresh record) never warn:
    a warning that fires for everything is read as noise and stops working.
    """
    blocking: list[dict[str, object]] = []
    advisory: list[dict[str, object]] = []
    seen: set[str] = set()
    for delivered, entry in chain(((True, item) for item in included), ((False, item) for item in excluded)):
        reason_code = str(entry.get("eligibility_reason", "") or "")
        known_reason = reason_code in _FRESHNESS_REASON_TEXT
        raw = entry.get("staleness")
        # The compact live receipt omits staleness for fresh exclusions.
        # An explicit freshness reason still warrants a warning.
        if not known_reason and not isinstance(raw, dict):
            continue
        staleness = raw if isinstance(raw, dict) else {}
        state = str(staleness.get("state", ""))
        staleness_reason = str(staleness.get("reason", "") or "")
        if staleness_reason == "unresolved":
            # The verdict says `open/unresolved`; the pack's advisory
            # vocabulary names the same fact `unresolved_open`, beside the
            # blocking `unresolved_expired` it must never be confused with.
            staleness_reason = "unresolved_open"
        if not known_reason and delivered and staleness_reason in ADVISORY_FRESHNESS_REASONS:
            # A still-fresh record inside a pre-deadline window (review-due or
            # TTL expiry): eligibility has nothing to say about it, so the
            # advance notice comes from the staleness verdict instead. Only a
            # DELIVERED record earns it -- an advisory on every unrelated
            # record in the store would page the operator about records this
            # task never touched, and once the deadline actually passes the
            # ordinary blocking warning fires for held-back records as before.
            reason_code, known_reason = staleness_reason, True
        if not known_reason and state in {"", "fresh", "not_checked"}:
            continue
        record_id = str(entry.get("record_id", ""))
        if not record_id or record_id in seen:
            continue
        seen.add(record_id)
        if not known_reason:
            reason_code = "freshness_unconfirmed"
        advisory_reason = reason_code in ADVISORY_FRESHNESS_REASONS
        # The limit truncates advisory notices first: an advance heads-up must
        # never displace the name of a record that actually left the pack --
        # naming those is the guarantee this list exists to keep.
        (advisory if advisory_reason else blocking).append(
            {
                "record_id": record_id,
                "state": state or "unknown",
                "reason_code": reason_code,
                "review_due_at": str(staleness.get("review_due_at", "") or ""),
                "expires_at": str(staleness.get("expires_at", "") or ""),
                "detail": _FRESHNESS_REASON_TEXT[reason_code],
                "delivered": bool(delivered),
                "next_action": _ADVISORY_NEXT_ACTIONS.get(reason_code, _FRESHNESS_NEXT_ACTION),
            }
        )
        if len(blocking) >= _FRESHNESS_WARNING_LIMIT:
            break
    return (blocking + advisory)[:_FRESHNESS_WARNING_LIMIT]

def freshness_reason_detail(reason_code: str) -> str:
    """Human text for one recall-pack freshness reason code, or "" when unknown.

    Public so other handoff surfaces can explain a record with the vocabulary
    the recall pack already emits instead of growing a parallel table that
    drifts from it. Read-only on purpose: adding a code to `_FRESHNESS_REASON_TEXT`
    also changes what `_freshness_warnings` treats as a freshness reason, so
    the table stays owned by recall. Membership no longer implies stale:
    codes in `ADVISORY_FRESHNESS_REASONS` describe a still-fresh record, and
    consumers that map "has a reason" to "is stale" must subtract that set.
    """
    return _FRESHNESS_REASON_TEXT.get(str(reason_code), "")

def _recall_evidence_fields(value: Any) -> dict[str, object]:
    evidence = value if isinstance(value, dict) else {}
    safe_evidence = _redact_nested_metadata(evidence)
    evidence = safe_evidence if isinstance(safe_evidence, dict) else {}
    # A private replay memo can hold a checked label for ranking. Its
    # presence must never change the evidence exposed by a warm selection.
    evidence.pop("_checked_label", None)
    return {
        "revision": int(evidence.get("revision", 0) or 0),
        "admission_mode": str(evidence.get("admission_mode") or ""),
        "source_class": str(evidence.get("source_class") or ""),
        "retention_class": str(evidence.get("retention_class") or ""),
        "evaluated_at": str(evidence.get("evaluated_at") or ""),
        "eligibility_reason": str(evidence.get("reason_code") or ""),
        "revalidation_evidence": evidence.get("revalidation_evidence", {}),
        "replay_evaluation": evidence,
    }

def _normalize_evaluator_timestamps(artifact: dict[str, Any]) -> dict[str, Any]:
    """Present legacy-naive ISO deadlines to the shared evaluator as UTC."""
    normalized = dict(artifact)
    for field, timestamp_key in (("retention", "expires_at"), ("revalidation", "deadline")):
        metadata = artifact.get(field)
        if not isinstance(metadata, dict) or not metadata.get(timestamp_key):
            continue
        parsed = _parse_utc_naive_as_utc(str(metadata[timestamp_key]))
        if parsed is None:
            continue
        normalized[field] = {**metadata, timestamp_key: parsed.isoformat().replace("+00:00", "Z")}
    return normalized

def _parse_utc_naive_as_utc(value: str) -> datetime | None:
    if value == "":
        return None
    try:
        parsed = strict_fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        # A boundary year with an offset may fall outside Python's UTC range.
        return None

def _replay_evaluation(artifact: dict[str, Any], result: dict[str, object]) -> dict[str, object]:
    try:
        identity = stable_artifact_identity(artifact)
    except ValueError:
        identity = {}
    revalidation = artifact.get("revalidation")
    # Invalid artifacts still need exclusion evidence. An arbitrary revision
    # must not abort recall or be coerced to a valid revision (e.g. True).
    revision = artifact.get("revision")
    if not isinstance(revision, int) or isinstance(revision, bool) or revision <= 0:
        revision = 0
        if identity:
            identity["revision"] = revision
    return {
        "schema_version": "omh_memory_replay_evaluation/v1",
        "artifact_identity": identity,
        "revision": revision,
        "admission_mode": str(result.get("admission_mode") or ""),
        "source_class": str(result.get("source_class") or ""),
        "retention_class": str(result.get("retention_class") or _retention_class(artifact)),
        "evaluated_at": str(result.get("evaluated_at", "")),
        "eligible": bool(result.get("eligible", False)),
        "reason_code": str(result.get("reason_code", "unknown")),
        "revalidation_evidence": {"deadline": str(revalidation.get("deadline", ""))} if isinstance(revalidation, dict) else {},
    }

def _retention_class(artifact: dict[str, Any]) -> str:
    retention = artifact.get("retention")
    return str(retention.get("class", "")) if isinstance(retention, dict) else ""

def normalized_summary_key(summary: str) -> str:
    """NFC, lowercase, collapsed-whitespace summary: the exact-duplicate identity.

    The one definition: capture (`omh.workflows.memory`) imports it from here,
    so its `duplicate_of` and recall's `duplicate_record` cannot disagree.
    """
    return " ".join(unicodedata.normalize("NFC", str(summary or "")).lower().split())

def record_subject(record: Mapping[str, object]) -> str:
    """A stored record's subject slug, or "" when it has none.

    A stored value outside the closed shape reads as no subject, so a
    hand-edited or corrupt field can never merge two records at selection.
    """
    value = record.get("subject")
    return value if isinstance(value, str) and MEMORY_SUBJECT_PATTERN.fullmatch(value) else ""

def normalize_memory_subject(value: object) -> str:
    """The subject a capture or correction declares: "" for none, else the slug.

    The shape is closed and nothing is rewritten to fit it: an upper-case
    letter, a space, an underscore, or a 49th character is refused, so the
    caller learns the rule instead of getting a subject it did not write.
    """
    if value is None or value == "":
        return ""
    if isinstance(value, str) and MEMORY_SUBJECT_PATTERN.fullmatch(value):
        return value
    raise ValueError("subject must match [a-z0-9][a-z0-9-]{0,47}")


def is_safe_spatial_slug(value: object) -> bool:
    """Return True when ``value`` is a safe cross-platform spatial slug."""
    if not isinstance(value, str) or not value:
        return False
    if (
        ".." in value
        or value.endswith(".")
        or value in _RESERVED_SPATIAL_SLUGS
        or value.split(".", 1)[0] in WINDOWS_RESERVED_DEVICE_STEMS
        or not MEMORY_SPATIAL_SLUG_PATTERN.fullmatch(value)
        or contains_credential_like_material(value)
    ):
        return False
    return True


def _normalize_spatial_slug(value: object, *, field: str) -> str:
    """Normalize an optional spatial hierarchy slug (`wing` or `room`).

    Allows absent/None/empty (returning ""), strips whitespace, lowercases, and
    enforces `[a-z0-9][a-z0-9._-]{0,47}` with no `..`, no trailing dots, no
    `index`/`index.md` collision, no Windows reserved device stems, and no
    credential-like material. Never echoes raw values in error messages.
    """
    if value is None or value == "":
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{field} must match [a-z0-9][a-z0-9._-]{{0,47}}")
    if "\x00" in value or contains_credential_like_material(value):
        raise ValueError(f"{field} contains unsafe or credential-like material")
    cleaned = value.strip().lower()
    if not cleaned:
        return ""
    if not is_safe_spatial_slug(cleaned):
        raise ValueError(f"{field} must be a safe cross-platform slug matching [a-z0-9][a-z0-9._-]{{0,47}}")
    return cleaned


def normalize_memory_wing(value: object) -> str:
    """Normalize an optional top-level spatial wing slug, or "" when absent."""
    return _normalize_spatial_slug(value, field="wing")


def normalize_memory_room(value: object) -> str:
    """Normalize an optional sub-topic spatial room slug, or "" when absent."""
    return _normalize_spatial_slug(value, field="room")


def _valid_spatial_slug(value: object) -> str:
    return value if isinstance(value, str) and is_safe_spatial_slug(value) else ""


def record_wing(record: Mapping[str, object]) -> str:
    """A stored record's validated wing slug, or "" when absent or invalid."""
    return _valid_spatial_slug(record.get("wing"))


def record_room(record: Mapping[str, object]) -> str:
    """A stored record's validated room slug, or "" when absent or invalid."""
    return _valid_spatial_slug(record.get("room"))


def build_spatial_map(records: Iterable[Mapping[str, object]]) -> dict[str, object]:
    """Summarize approved records by optional `wing` -> `room` counts (metadata only)."""
    wings: dict[str, dict[str, Any]] = {}
    unassigned = 0
    for record in records:
        wing = record_wing(record)
        room = record_room(record)
        if not wing and not room:
            unassigned += 1
            continue
        wing_key = wing or "general"
        entry = wings.setdefault(wing_key, {"record_count": 0, "rooms": {}})
        entry["record_count"] += 1
        if room:
            rooms = entry["rooms"]
            rooms[room] = int(rooms.get(room, 0)) + 1
    ordered_wings = {
        wing_name: {
            "record_count": int(entry["record_count"]),
            "rooms": dict(sorted(entry["rooms"].items())),
        }
        for wing_name, entry in sorted(wings.items())
    }
    return {
        "wings": ordered_wings,
        "wing_count": len(ordered_wings),
        "room_count": sum(len(entry["rooms"]) for entry in ordered_wings.values()),
        "unassigned_records": unassigned,
    }

# A fact that states how something stands at one moment: "As of 2026-10-30
# (v0.1.7), nanran has ...", "nanran v0.1.13 added ...", "nanran v0.1.16:
# ...". The next release turns it into a past state, and a later save of the
# new state is a second record unless it names this one in `replaces`; on the
# owner's store 8 such records sat side by side, none ever replaced. The
# capture stays durable and nothing is aged or hidden: the result only tells
# the model how to retire it when the state moves on. Closed set; a version
# alone ("requires Hermes v0.22.5", "tags look like v1.2.3") is not a cue,
# and neither is any summary carrying constraint wording. The one definition:
# capture's advice and the recall marker (`memory_records`, tool recall) both
# read it here.
_POINT_IN_TIME_CUES = (
    re.compile(r"\bas of (?:\d{4}-\d{2}-\d{2}|v\d+\.\d+(?:\.\d+)*)\b", re.IGNORECASE),
    re.compile(r"\bin v\d+\.\d+(?:\.\d+)*\b", re.IGNORECASE),
    re.compile(r"(?<![\w.])v\d+\.\d+(?:\.\d+)* (?:added|adds|removed|removes|introduced|introduces|ships|shipped)\b", re.IGNORECASE),
    re.compile(r"^[\w.-]+ v\d+\.\d+(?:\.\d+)*:", re.IGNORECASE),
    # Korean point-in-time snapshot cues: exclude bare "현재" (same discipline
    # as English excluding bare "current"); require snapshot qualifiers or
    # date/version/time-anchored "기준으로".
    re.compile(r"(?:^|[^가-힣])(?:현재\s*(?:상태|시점|기준|버전|설정)|지금\s*기준|오늘\s*기준)"),
    re.compile(
        r"(?:\d{4}(?:-\d{2}-\d{2}|년(?:\s*\d{1,2}월(?:\s*\d{1,2}일)?)?)|\d{1,2}월(?:\s*\d{1,2}일)?|v\d+\.\d+(?:\.\d+)*|지금|오늘|현재|현\s*시점|이\s*시점|이번\s*주|이번\s*달)\s*기준으로",
        re.IGNORECASE,
    ),
    # Japanese point-in-time snapshot cues: exclude bare "現在"; require
    # "現時点", qualified "現在(時点|の(状態|バージョン|設定))", or
    # time/version-anchored "時点(で|の)".
    re.compile(r"(?:現時点|現在(?:時点|の(?:状態|バージョン|設定)))"),
    re.compile(
        r"(?:\d{4}[年/-]\d{1,2}(?:[月/-]\d{1,2}日?)?|\d{1,2}月(?:\d{1,2}日)?|v\d+\.\d+(?:\.\d+)*|この|現|今)\s*時点(?:で|の|$|[\s、。,:])",
        re.IGNORECASE,
    ),
    # Chinese point-in-time snapshot cues ("目前", "截至", "当前状态").
    re.compile(r"(?:目前|截至|当前状态)"),
)
_CONSTRAINT_WORDS = re.compile(
    r"\b(?:requires?|required|minimum|at least|or newer|or later|pin|pinned|must|never|stay|frozen|compatible|below|above|prefers?)\b"
    r"|(?:반드시|필수|절대|고정한다|선호한다|必須|固定する|必须|严禁)",
    re.IGNORECASE,
)
# Statements of what is or was decided: three of the owner's eight snapshots
# were saved as decisions ("As of 2026-11-01 (v0.1.15), nanran's sidebar
# groups papers into folders"). A lesson or procedure keeps holding.
_POINT_IN_TIME_RECORD_TYPES = ("fact", "episode", "decision")

def point_in_time_cue(summary: str, record_type: str) -> bool:
    """Whether a capture states a point-in-time state that a later save should replace."""
    normalized = unicodedata.normalize("NFC", str(summary or ""))
    return (
        record_type in _POINT_IN_TIME_RECORD_TYPES
        and not _CONSTRAINT_WORDS.search(normalized)
        and any(pattern.search(normalized) for pattern in _POINT_IN_TIME_CUES)
    )

def memory_summary_terms(summary: str) -> frozenset[str]:
    """The stemmed index terms of one summary, as a set (capture's similarity hint)."""
    return frozenset(_memory_index_terms(str(summary or "")))

def _approval_order(record: Mapping[str, object]) -> tuple[bool, datetime | None]:
    """Order by UTC instant, keeping unknown times below every known one."""
    approved = _parse_utc_naive_as_utc(str(record.get("approved_at") or ""))
    return (approved is not None, approved)

def newest_record(records: list[Mapping[str, object]]) -> Mapping[str, object]:
    """The newest `approved_at` among records; the smaller record id on an equal stamp.

    One rule for "which value of a subject is current", read by recall's
    subject collapse and by capture's subject hint, so the two never disagree.
    Approval stamps whole seconds, so two captures in one second tie on the
    stamp and the record id decides.
    """
    if len(records) == 1:
        return records[0]
    # max() returns the first maximal element, so sorting by record id first
    # makes the smaller id win an equal approved_at.
    return max(
        sorted(records, key=lambda record: str(record.get("record_id", ""))),
        key=_approval_order,
    )

class _QueryDocument(NamedTuple):
    length: int
    unstemmed: bool
    fields: dict[str, Counter[str]] | None


class LiveTerms:
    """Bounded lexical projection tied to a provider's decoded rows.

    No queries, weights, eligibility or search results persist. An uncovered
    document falls through to the ordinary tokenizer, including phrases
    whose acronym expansion depends on the spelling of the current query.
    """

    def __init__(self, *, packed: bool = False) -> None:
        self._packed: dict[bytes, bytes] | None = {} if packed else None
        self._rows: dict[int, tuple[dict[str, Any], tuple[tuple[str, ...], tuple[str, ...], str]]] = {}
        self._summary_keys: dict[str, str] = {}
        self._words: dict[str, str] = {}
        self._remaining = 32 * 1024 * 1024 if packed else 262144

    def lookup(
        self, record: dict[str, Any], text: str, *, _stem: Callable[[str], str] | None = None,
    ) -> tuple[tuple[str, ...], tuple[str, ...], str] | None:
        if self._packed is not None:
            # Restoring a page creates new objects. Bind only the two
            # lexical inputs and retain no reference to a restored row.
            if len(text) > 2048:
                return None
            try:
                key = hashlib.sha256(marshal.dumps((text, record.get("tags")), 2)).digest()
            except (ValueError, OverflowError, RecursionError):
                return None
            data = self._packed.get(key)
            if data is not None:
                return marshal.loads(data)
            if self._remaining <= 0 or len(self._packed) >= 131_072:
                return None
            words = tuple(_memory_token_list(text))
            stems = tuple(map(_stem_memory_token, words))
            tags = " ".join(_normalize_tags(record.get("tags", [])))
            data = marshal.dumps((words, stems, tags), 4)
            if len(key) + len(data) <= self._remaining:
                self._packed[key] = data
                self._remaining -= len(key) + len(data)
            return words, stems, tags
        cached = self._rows.get(id(record))
        if cached is not None and cached[0] is record:
            return cached[1]
        if self._remaining <= 0 or len(text) > 2048:
            return None
        tokens = _memory_token_list(text)
        tags = " ".join(_normalize_tags(record.get("tags", [])))
        cost = 1 + len(tokens) + (len(text) + len(tags)) // 16
        if cost > self._remaining:
            self._remaining = 0
            return None
        self._remaining -= cost
        words = tuple(map(self._words.setdefault, tokens, tokens))
        # Borrow the selection's stem memo while filling decoded rows. Packed
        # rows keep their own string identities for marshal's byte accounting.
        stem = _stem if _stem is not None else _stem_memory_token
        stems = tuple(self._words.setdefault(word, word) for word in map(stem, words))
        projection = words, stems, tags
        self._rows[id(record)] = (record, projection)
        return projection

    def summary_key(self, text: str) -> str:
        """Share exact duplicate keys only within this bounded decoded window."""
        if self._packed is not None or len(text) > 500:
            return normalized_summary_key(text)
        cached = self._summary_keys.get(text)
        if cached is not None:
            return cached
        key = normalized_summary_key(text)
        # Charge both strings at the same per-character rate as a lexical
        # row. If no space remains, keep the tokenizer's existing entries.
        cost = 1 + (len(text) + len(key)) // 16
        if cost <= self._remaining:
            self._remaining -= cost
            self._summary_keys[text] = key
        return key


def _query_documents(
    records: list[dict[str, Any]], query_tokens: set[str], terms: set[str],
    *, index: LiveTerms | None = None,
) -> list[_QueryDocument]:
    """Retain only matching frequencies, but count every token for length.

    Stemming and repeated short fields are reused within one selection. Neither
    the memoized vocabulary nor record text survives into another conversation.
    """
    stem = lru_cache(maxsize=2048)(_stem_memory_token)

    def project(tokens: list[str]) -> Counter[str]:
        return Counter(term for term in map(stem, tokens) if term in terms)

    @lru_cache(maxsize=128)
    def short_field(text: str) -> tuple[Counter[str], bool]:
        tokens = _memory_token_list(text)
        return project(tokens), not query_tokens.isdisjoint(tokens)

    # Many summaries differ only in words this query never asks for. Share
    # those identical projections for this call, never the record or query
    # between calls. None of the counters are mutated after construction.
    @lru_cache(maxsize=256)
    def projection(
        hits: tuple[str, ...], tag_text: str, record_type: str,
    ) -> dict[str, Counter[str]]:
        return {"summary": Counter(hits), "tags": short_field(tag_text)[0],
                "record_type": short_field(record_type)[0]}

    # Many rows have identical query evidence. Keep the frequency cache
    # independent of length and exactness so scoring can still share it.
    # All three memos belong to this selection alone.
    @lru_cache(maxsize=256)
    def document(
        length: int, exact: bool, hits: tuple[str, ...], tag_text: str, record_type: str,
    ) -> _QueryDocument:
        return _QueryDocument(length, exact, projection(hits, tag_text, record_type))

    @lru_cache(maxsize=128)
    def absent(length: int) -> _QueryDocument:
        return _QueryDocument(length, False, None)

    acronyms = {token for token in query_tokens if 2 <= len(token) <= 4 and token.isascii() and token.isalpha()}
    matches = terms.__contains__
    documents = []
    for record in records:
        text = str(record.get("summary", ""))
        indexed = index.lookup(record, text, _stem=stem) if index is not None else None
        if indexed is not None:
            summary, stems, tag_text = indexed
        else:
            summary = _memory_token_list(text)
            stems = tuple(map(stem, summary))
            tag_text = " ".join(_normalize_tags(record.get("tags", [])))
        length = len(summary)
        if acronyms and "/" in text:
            extra = list(_named_acronyms(text, acronyms))
            if extra:
                stems = (*stems, *map(stem, extra))
                summary = (*summary, *extra)
        tags, tag_match = short_field(tag_text)
        if not tags and terms.isdisjoint(stems):
            documents.append(absent(length))
            continue
        hits = tuple(filter(matches, stems))
        documents.append(document(
            length, tag_match or not query_tokens.isdisjoint(summary), hits,
            tag_text if tags else "", str(record.get("record_type", "")),
        ))
    return documents


def _memory_query_split(query: str) -> tuple[list[str], list[str]]:
    """The query's index tokens (unstemmed) as (content, listed).

    Content tokens are what is left after the closed lists, and only they
    count toward coverage and overlap. Listed tokens are the rest -- function
    words, chat fillers, Korean function runs, the cut Japanese and Chinese
    words -- and they only order records of equal coverage: "is there a quick
    start?" has one content word, "start", and "quick" then puts the quick
    start guide above "Standups start at 9:30".

    A listed word is content again when the raw query writes it all in
    capitals or capitalized mid-sentence (`_kept_listed_words`), and every
    listed word is content when no content token longer than two Latin
    characters is left: "what is it?" is scored on "what" rather than as no
    query, and "where do thanks go?" on "thanks" as well as "go". Two things
    come before that fallback. A two-letter word the raw query writes in
    capitals (PR, CI, DB; not the interjections OK, HI, PS) is a name, by the
    same case rule, so it counts as content left: "honestly what about CI" is
    scored on CI. And the Korean suffix strip never causes the fallback: when
    the stripped content collapses, the content without the strip is tried
    first, so "pr 어떻게 해야돼" keeps 해야돼 as content, as it did before the
    strip, instead of promoting 어떻게.
    """
    raw = str(query or "")
    if not raw.strip():
        return [], []
    every = _memory_token_list(raw)
    kept = _kept_listed_words(raw)
    content = _memory_token_list(raw, query=True, kept=kept)
    if _no_content_left(content) and not set(content) & _written_acronyms(raw):
        unstripped = _memory_token_list(raw, query=True, kept=kept, strip=False)
        content = every if _no_content_left(unstripped) else unstripped
    return content, list((Counter(every) - Counter(content)).elements())

def _memory_query_tokens(query: str) -> list[str]:
    """The content tokens of `_memory_query_split`."""
    return _memory_query_split(query)[0]

class MemoryRelevance(NamedTuple):
    """Per-record relevance of one selection, in record order.

    ``coverage`` is the primary relevance key: twice the number of distinct
    content terms a record matches in its summary or tags, plus one for each
    of them that is one of its tags (the old overlap scorer's 10-per-term,
    5-per-tag shape, without the record type). ``scores`` orders records only
    within an equal coverage: term frequency and length normalization over
    the content and listed terms, with no idf, in integer thousandths.
    ``unstemmed`` says whether the record shares an unstemmed content token in
    its summary or tags, store-common ones included. ``common_only`` marks a
    record matching only shared words (`_store_common_terms` or a repeated
    phrase in `_parallel_summary_noise`):
    it scores 0 at coverage 0 like a record that matched nothing, and the
    selector names it apart.
    """

    scores: list[int]
    unstemmed: list[bool]
    coverage: list[int]
    common_only: list[bool]


def _term_contributions(document: Mapping[str, Counter[str]], terms: Iterable[str], *, norm: float) -> list[int]:
    """Each matching term's contribution to one record, in integer millionths, in term order.

    BM25F's saturation of the weighted field counts, without idf. Rounding
    each term before the sum is what makes the total independent of the order
    terms arrive in and of the host's float rounding: integers add exactly. A
    test passes the same terms in permuted orders.
    """
    contributions: list[int] = []
    for term in terms:
        weighted = (
            document["summary"][term] / norm
            + _RECALL_BM25_TAG_WEIGHT * document["tags"][term]
            + _RECALL_BM25_RECORD_TYPE_WEIGHT * document["record_type"][term]
        )
        if weighted <= 0:
            continue
        contributions.append(round(weighted * (_RECALL_BM25_K1 + 1) / (weighted + _RECALL_BM25_K1) * 1_000_000))
    return contributions


def _store_common_terms(
    records: list[dict[str, Any]],
    documents: list[_QueryDocument],
    query_terms: list[str],
    live: list[bool] | None,
    *, index_terms: LiveTerms | None = None,
) -> frozenset[str]:
    """The query terms most of the servable candidates hold; none when the rule is off.

    The count runs over the live, distinct candidates. `live` marks the
    records the pack could serve -- the selector leaves out subject-superseded
    and inspection-only candidates; None counts every record -- and records
    whose summaries are equal after normalization (`normalized_summary_key`)
    count once, since the pack keeps one of them. Otherwise a subject's old
    values, or copies of one record, would make their own words common and
    hold back the one record that can be served.

    A term is store-common when more than `_RECALL_COMMON_TERM_SHARE_PCT`
    percent of those records hold it in their summary or tags, counted in the
    index terms the ranker matches on (stemmed words and CJK bigrams alike),
    and only when there are at least `_RECALL_COMMON_TERM_MIN_CANDIDATES` of
    them. In a store about one project its name is in most records, and a
    query that named the project matched every one of them on that word
    alone, so the tie-breaks decided which of them filled the pack.

    This is not idf. Nothing is weighted by rarity: a rare term counts exactly
    as before, and a common term keeps its term-frequency score
    (`_memory_relevance` scores it like a listed word). The one change is that
    a majority term no longer makes a record match on its own. When every
    content term of the query is common, none is returned and the query is
    scored as before: a store whose records all say "release" still answers
    "release" with them.
    """
    if (len(query_terms) < 2 or len(records) < _RECALL_COMMON_TERM_MIN_CANDIDATES
            or not any(document.fields for document in documents)):
        return frozenset()
    # Identical projections that cover the whole query cannot suppress
    # a term. Every live subset and every distinct summary holds them all.
    # Partial matches still need the ordinary distinct-summary count.
    first = documents[0].fields
    if (first and all(first["summary"][term] or first["tags"][term] for term in query_terms)
            and all(doc.fields is first for doc in documents)):
        return frozenset()
    # Keep one reference per distinct summary. Equal hit patterns share
    # the same immutable set. Only duplicate summaries with different tags
    # need a union. Nonmatches still count in the denominator.
    held_by_record: dict[str | int, frozenset[str]] = {}
    empty: frozenset[str] = frozenset()
    held_by_projection: dict[int, frozenset[str]] = {}
    summary_key = index_terms.summary_key if index_terms else normalized_summary_key
    for index, (record, document) in enumerate(zip(records, documents)):
        if live is not None and not live[index]:
            continue
        key = summary_key(str(record.get("summary", ""))) or index
        fields = document.fields
        held = empty
        if fields:
            held = held_by_projection.get(id(fields))
            if held is None:
                held = frozenset(term for term in query_terms if fields["summary"][term] or fields["tags"][term])
                if len(held_by_projection) < 512:
                    held_by_projection[id(fields)] = held
        previous = held_by_record.setdefault(key, held)
        if previous is not held:
            held_by_record[key] = previous | held
    count = len(held_by_record)
    if count < _RECALL_COMMON_TERM_MIN_CANDIDATES:
        return frozenset()
    common = frozenset(
        term
        for term in query_terms
        if 100 * sum(1 for held in held_by_record.values() if term in held) > _RECALL_COMMON_TERM_SHARE_PCT * count
    )
    return frozenset() if len(common) == len(query_terms) else common


# A small family can repeat a label without making it store-common.
# Focus only on a literal name in a repeated opening phrase. Bound the
# extra work even when an entire large store matches a broad question.
_FAMILY_MIN_NAMES = 3
_FAMILY_MATCH_LIMIT = 256
_FAMILY_WORD = re.compile(r"[\w/-]+")
_SINGLE_LOOKUP = re.compile(
    r"^(?:which|what|where|when|who|how)\b(?:\s+[\w/-]+){0,3}\s+(?:does|is|was|did|has)\b",
    re.IGNORECASE,
)
_KOREAN_LOOKUP = re.compile(r"(?:어디|무엇|언제|얼마|몇|뭐|알려|[가-힣](?:은|는|이|가)\s*\?\s*$)")
_FAMILY_BROAD = frozenset({
    "all", "any", "each", "every", "everything", "others", "other", "except",
    "excluding", "besides", "including", "include", "remaining", "rest", "same",
    "not", "neither", "without", "across", "alternatives", "다", "전체", "모두",
    "모든", "전부", "다른", "나머지", "제외", "빼고", "말고", "포함", "외에", "같은",
})


def _parallel_summary_noise(
    records: list[dict[str, Any]], documents: list[_QueryDocument], query: str,
    query_tokens: set[str], query_terms: set[str], live: list[bool] | None, coverage: list[int],
) -> set[int]:
    """Find peers that only match the shared part of a named lookup.

    In "room Maple location", both "room Cedar location ..." and "room
    Birch location ..." are weak matches. Require three different names in
    the same place, the same surrounding words, a literal name and a
    matching query anchor and strictly less evidence. A tag, another named match or
    even one independently matched topic keeps a peer in contention.
    """
    if len(query_terms) < 2 or not query_tokens.isdisjoint(_FAMILY_BROAD):
        return set()
    # A mention in an instruction, example or list is not a request to
    # discard the other answers. Require an affirmative lookup form.
    question = unicodedata.normalize("NFC", query).strip()
    english = _SINGLE_LOOKUP.match(question)
    korean = _KOREAN_LOOKUP.search(question)
    multiple = question.lower().startswith(("compare ", "which ", "what "))
    if not (english or korean or multiple):
        return set()
    rows = []
    for i, points in enumerate(coverage):
        if points and (live is None or live[i]):
            rows.append(i)
            if len(rows) > _FAMILY_MATCH_LIMIT:
                return set()
    if len(rows) < _FAMILY_MIN_NAMES:
        return set()
    raw = _FAMILY_WORD.findall(question)
    literal = [word.lower() for word in raw]
    if not _FAMILY_BROAD.isdisjoint(literal):
        return set()
    literal_names = set(literal) & query_tokens
    # With no matching name, require a capitalized identifier *between*
    # two matching words, in order, before suppressing a whole family.
    # Merely asking about one attribute must never create a negative hit.
    missing_slots = {
        (_stem_memory_token(literal[j - 1]), _stem_memory_token(literal[j + 1])): _stem_memory_token(literal[j])
        for j in range(1, len(raw) - 1)
        if english and raw[j][0].isupper() and literal[j] in literal_names
        and literal[j] not in _QUERY_DROPPED_WORDS
        and literal[j - 1] in literal_names and literal[j + 1] in literal_names
    }
    if not missing_slots and len({coverage[i] for i in rows}) == 1:
        return set()
    families: dict[tuple[str, ...], list[tuple[int, str, set[str], bool]]] = {}
    for i in rows:
        fields = documents[i].fields
        if not fields or not query_terms.isdisjoint(fields["tags"]):
            continue
        hits = query_terms.intersection(fields["summary"])
        original = _FAMILY_WORD.findall(unicodedata.normalize("NFC", str(records[i].get("summary", ""))))[:6]
        words = [word.lower() for word in original]
        scope = records[i].get("scope")
        if not isinstance(scope, Mapping):
            scope = {}
        for j, name in enumerate(words[:4]):
            if len(name) < 2 or name.isdecimal() or j + 2 >= len(words):
                continue
            if not korean and not (original[j][0].isupper() or any(c.isdigit() for c in name)):
                continue
            before, after = words[j - 1] if j else "", words[j + 1]
            if _stem_memory_token(before) not in query_terms and _stem_memory_token(after) not in query_terms:
                continue
            named = name in literal_names
            frame = (str(scope.get("kind")), str(scope.get("ref")), *words[:j], "", *words[j+1:j+3])
            families.setdefault(frame, []).append((i, name, hits, named))
    noise: set[int] = set()
    protected: set[int] = set()
    for frame, members in families.items():
        if len({name for _, name, _, _ in members}) < _FAMILY_MIN_NAMES:
            continue
        names = {name for _, name, _, named in members if named}
        if not (english or korean) and len(names) < 2:
            continue
        targets = [hits for _, _, hits, named in members if named]
        # All requested topics must be accounted for by the named
        # records. In particular, a comparison mentioning a neighbour
        # cannot be answered using the named subject alone.
        if targets:
            unmatched = query_terms.difference(*targets)
            if english:
                unmatched.discard(_stem_memory_token("use"))
                if question.lower().startswith("how often "):
                    unmatched.discard("often")
            if len(names) >= 2:
                unmatched.difference_update({_stem_memory_token("compare"), "각각"})
            if unmatched:
                continue
        if not targets:
            pos = frame.index("", 2)
            if pos <= 2:
                continue
            slot = (_stem_memory_token(frame[pos - 1]), _stem_memory_token(frame[pos + 1]))
            missing = missing_slots.get(slot)
            if not missing or any(name in query_tokens for _, name, _, _ in members):
                continue
            # Do not lose a separately matching attribute or a second
            # subject when the question also names an unknown one.
            if all(query_terms - hits == {missing} for _, _, hits, _ in members):
                noise.update(i for i, _, _, _ in members)
            continue
        for i, name, hits, named in members:
            if named or name in query_tokens:
                protected.add(i)
            elif any(hits < target for target in targets):
                noise.add(i)
    return noise - protected


def _memory_relevance(
    records: list[dict[str, Any]], query: str, live: list[bool] | None = None,
    *, index_terms: LiveTerms | None = None,
) -> MemoryRelevance:
    """Relevance of each record to the query against this candidate set:
    query-term coverage first, then term frequency and length.

    Coverage (`MemoryRelevance.coverage`) counts the distinct content terms a
    record matches, twice, plus one per matched tag. The old score counted
    every shared word alike, so a chat message sharing "the plan for" with an
    offsite note outranked the one record about the backup it asked about;
    the closed lists now drop those words from coverage, and the backup
    record matches more of what is left.

    Within one coverage the score is BM25F without idf: how often the terms
    occur, saturating, in a summary normalized for length, with tag hits
    weighted up. There is no rarity weight on purpose. Rarity is unbounded: in
    a store of statements any chat word the closed lists miss is held by one
    record and outweighs a topic word several records share, so with idf the
    review's blind probes put "어케 해야 할지 모르면 위키를 먼저 본다" above
    every deploy record for "배포 어케 해" -- both cover one term, and 어케 was
    the rarer. Without idf two records covering one term each tie on the
    words, and recency and usage decide as they did before this scorer. With
    idf inside the coverage band, no case in the recall corpus or either
    holdout changed when it was removed; only the unit tests that pinned idf
    itself moved.

    The listed query words (`_memory_query_split`) take part here and nowhere
    else: they never make a record match and never add coverage, but between
    two records that match the same content words, the one that also says
    "quick" is the quick start guide.

    A store-common query term (`_store_common_terms`) is scored like a listed
    word too: it never makes a record match and never adds coverage, except
    in a record that carries it as a tag, since a tag is the captor's label
    for the topic. A record whose only matches are common terms scores 0 at
    coverage 0 and is marked `common_only`. It keeps its `unstemmed` flag, so
    when its common word is the query's only unstemmed hit, a stemmed match
    in another record still counts: in a store where most records name the
    team, "team backup" still reaches "Backups rotate weekly". Which terms are
    common is counted over the records `live` marks (all of them when it is
    None); every record is still scored, and length is still normalized over
    all of them.

    Fields: summary hits are length-normalized, a tag hit weighs
    `_RECALL_BM25_TAG_WEIGHT`, and the weighted counts saturate together
    (BM25F). The record type weighs `_RECALL_BM25_RECORD_TYPE_WEIGHT`, but only
    in a record that also has a summary or tag hit, and never in coverage: a
    type is a category, so "any facts about deploys?" must not pull in every
    fact record.

    Length is counted in whole multiples of the candidates' average summary
    length, never below one, rather than as a continuous ratio. Continuous
    normalization reorders two records covering the same query terms by a
    one-word length difference, which overrode the recency tie-break the
    `record_limit_truncation_reports_over_budget` recall case pins. Counted in
    whole multiples, two near-average records tie and recency and usage still
    decide them, while a record at least twice the average is discounted: a
    long checklist that mentions a word once no longer beats the short record
    about that word. The step is a cliff, not a slope: a record at 1.99 times
    the average is not discounted at all, and adding or removing short records
    moves the average and so can move a record across it. CJK text counts its
    run and its bigrams as tokens, so a Korean summary is "longer" than an
    English one of the same meaning; both effects only reorder records whose
    other evidence ties. Integer arithmetic decides the multiple.

    Each term's contribution is rounded to integer millionths before it is
    added (`_term_contributions`). A score of 0 means no content term matched,
    or only store-common ones did; any other match scores at least 1. No
    query, or one with no terms at all, scores every record 1 at coverage 0
    and counts as matched.
    """
    query_tokens, listed_tokens = _memory_query_split(query)
    query_terms = sorted({_stem_memory_token(token) for token in query_tokens})
    if not query_terms:
        return MemoryRelevance([1] * len(records), [True] * len(records), [0] * len(records), [False] * len(records))
    listed_terms = sorted({_stem_memory_token(token) for token in listed_tokens} - set(query_terms))
    all_terms = [*query_terms, *listed_terms]
    documents = _query_documents(records, set(query_tokens), set(all_terms), index=index_terms)
    common = _store_common_terms(records, documents, query_terms, live, index_terms=index_terms)
    count = len(documents)
    total_length = sum(document.length for document in documents)
    scores: list[int] = []
    unstemmed: list[bool] = []
    coverage: list[int] = []
    common_only: list[bool] = []
    # The projection and the length multiple fully determine the score.
    # Documents keep projections alive throughout this selection.
    by_projection: dict[tuple[int, int], tuple[int, int, bool, bool]] = {}
    for length, exact_hit, document in documents:
        if not document:
            scores.append(0)
            unstemmed.append(False)
            coverage.append(0)
            common_only.append(False)
            continue
        multiple = max(1, (length * count) // total_length) if total_length else 1
        key = id(document), multiple
        result = by_projection.get(key)
        if result is None:
            held = [term for term in query_terms if document["summary"][term] or document["tags"][term]]
            matched = [term for term in held if term not in common or document["tags"][term]]
            score = 0
            if matched:
                norm = 1 - _RECALL_BM25_B + _RECALL_BM25_B * multiple
                contributions = _term_contributions(document, all_terms, norm=norm)
                score = max(1, (sum(contributions) + 500) // (1_000_000 // _RECALL_SCORE_SCALE))
            points = 2 * len(matched) + sum(1 for term in matched if document["tags"][term])
            result = score, points, bool(held), bool(held and not matched)
            if len(by_projection) < 512:
                by_projection[key] = result
        score, points, has_content, only_common = result
        scores.append(score)
        unstemmed.append(exact_hit and has_content)
        coverage.append(points)
        common_only.append(only_common)
    if not common and len(query_terms) >= 2 and any(scores):
        for i in _parallel_summary_noise(records, documents, query, set(query_tokens), set(query_terms), live, coverage):
            scores[i], coverage[i], common_only[i] = 0, 0, True
    if not any(scores) and not any(common_only):
        # One unique whole-phrase alias counts as one exact summary topic.
        # Never mix aliases with literal matches or alter capture/index terms.
        index = unique_bilingual_topic(query, records, live)
        if index is not None:
            scores[index], coverage[index], unstemmed[index] = _RECALL_SCORE_SCALE, 2, True
    return MemoryRelevance(scores, unstemmed, coverage, common_only)

def _memory_relevance_scores(records: list[dict[str, Any]], query: str) -> list[int]:
    """The scores of `_memory_relevance`."""
    return _memory_relevance(records, query).scores

# Latin letters past ASCII: Latin-1 letters (minus the multiplication and
# division signs), Latin Extended-A/B and Latin Extended Additional, plus the
# combining marks NFC leaves uncomposed. They are word characters, not
# separators: without them "déploiement" indexed as "ploiement". Other
# alphabets (Cyrillic, Greek, ...) are deliberately not added here and keep the
# no-indexable-tokens fallback.
_MEMORY_LATIN_EXTRA = "\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u024f\u1e00-\u1eff\u0300-\u036f"

_MEMORY_WORD_TOKEN = re.compile(rf"[a-z0-9_/{_MEMORY_LATIN_EXTRA}-]{{3,}}")

_MEMORY_SHORT_ASCII_TOKEN = re.compile(
    rf"(?<![a-z0-9_/{_MEMORY_LATIN_EXTRA}-])[a-z0-9]{{2}}(?![a-z0-9_/{_MEMORY_LATIN_EXTRA}-])"
)

_MEMORY_SHORT_STOPWORDS = frozenset(
    {
        "am", "an", "as", "at", "be", "by", "do", "he", "if", "in", "is", "it",
        "me", "my", "no", "of", "oh", "on", "or", "so", "to", "up", "us", "we",
    }
)

_MEMORY_CJK_CHARS = r"\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7a3"
_MEMORY_CJK_RUN = re.compile(rf"[{_MEMORY_CJK_CHARS}]+")

# Query-side function words: a question's interrogatives, auxiliaries,
# pronouns, articles and common prepositions. They carry no topic, so they
# never make a record match and never add coverage ("how do we deploy?" once
# led with "How expenses are filed ..."); they only order records that match
# the same content words (`_memory_query_split`). Query side only -- a record
# keeps every word. Closed on purpose, like `_MEMORY_SHORT_STOPWORDS`: this is
# not a language model, and a word not listed is content. "may" is left out
# because it is also a month name.
_QUERY_FUNCTION_WORDS = frozenset(
    {
        "how", "what", "when", "where", "which", "who", "whom", "whose", "why",
        "do", "does", "did", "am", "is", "are", "was", "were", "be", "been", "being",
        "have", "has", "had", "can", "could", "shall", "should", "will", "would", "might", "must",
        "me", "my", "mine", "we", "us", "our", "ours", "you", "your", "yours", "he", "him", "his",
        "she", "her", "hers", "they", "them", "their", "theirs", "it", "its",
        "the", "this", "that", "these", "those", "any", "some",
        "about", "for", "from", "of", "to", "in", "on", "at", "by", "with", "into", "onto",
        "and", "or", "but", "if", "so", "than", "then",
        "please", "hey", "hello", "thanks",
    }
)

# Query-side chat fillers: words a person wraps a question in ("can you remind
# me", "quick question:", "does anyone know") that carry no topic. Same rule as
# `_QUERY_FUNCTION_WORDS` -- query side only, closed, ordering within one
# coverage only, a word not listed is content -- kept apart so the two lists
# stay reviewable.
_QUERY_CHAT_FILLERS = frozenset(
    {
        "remind", "reminder", "remember", "quick", "question", "questions", "anyone", "anybody",
        "someone", "somebody", "need", "needs", "tell", "know", "wondering", "wonder", "curious",
        "just", "again", "also", "ask", "okay", "sorry", "thank",
        # Hedges and intensifiers a person opens or pads a question with.
        "honestly", "literally", "basically", "actually", "kinda", "sorta", "really", "totally",
        "anyway", "anyways",
    }
)

# What the query drops by word, function words and fillers together.
_QUERY_DROPPED_WORDS = _QUERY_FUNCTION_WORDS | _QUERY_CHAT_FILLERS

# Two-letter all-caps words that are interjections, not names.
_QUERY_CAPITAL_INTERJECTIONS = frozenset({"ok", "hi", "ps"})
_ACRONYM_EXCLUSIONS = _MEMORY_SHORT_STOPWORDS | _QUERY_DROPPED_WORDS | _QUERY_CAPITAL_INTERJECTIONS

# Two standalone capitalized initialisms. Keep path components, URLs,
# filenames and longer identifiers opaque, and allow attached CJK particles.
_SUMMARY_ACRONYM_PAIR = re.compile(
    rf"""(?:^|[\s(\["'\x60‘“（「『【{_MEMORY_CJK_CHARS}])"""
    r"([A-Z]{2,4})/([A-Z]{2,4})"
    rf"""(?=$|[\s)\]"'\x60’”）」』】。、，！？{_MEMORY_CJK_CHARS}]|[.,;:!?](?:$|\s))"""
)


def _named_acronyms(text: str, query_tokens: set[str]) -> Iterable[str]:
    """A query naming CI finds CI/CD in prose. A CI/CD query stays literal.

    Project only explicitly named halves into summary hits. This keeps the
    base length, capture similarity, tags and stored index vocabulary intact.
    """
    for left, right in _SUMMARY_ACRONYM_PAIR.findall(text):
        pair = (left.lower(), right.lower())
        if not _ACRONYM_EXCLUSIONS.isdisjoint(pair):
            continue
        for term in pair:
            if term in query_tokens:
                yield term


# Korean runs matched whole, never by bigram: a bare verb ending or a
# colloquial filler (어케 for 어떻게, 혹시 "by any chance") carries no topic.
# Interrogatives are matched by prefix instead (below). A one-syllable run such
# as 좀 is never a token, so it needs no entry.
_QUERY_FUNCTION_RUNS = frozenset(
    {
        "누가", "누구", "누구야", "누구지", "누구예요", "누구인가요", "무엇", "무엇을", "무엇이", "무엇인가요",
        "뭐야", "뭐지", "뭐였지", "뭐였더라", "뭐예요", "뭐에요", "무슨", "어떤", "어떻게", "어때", "어때요",
        "어디", "어디야", "어디서", "어디에", "언제", "언제야", "언제지", "얼마나",
        "해요", "했지", "했어", "했어요", "하지", "하나요", "합니까", "할까", "할까요", "되나요", "됐지",
        "있어", "있나요", "있지", "없어", "인가요", "이야", "이지", "일까", "알려줘", "알려줘요", "말해줘", "해줘",
        "어케", "어캐", "어떡해", "혹시",
        # Discourse fillers and connectives (그냥, 근데, 일단, 아니, ...),
        # intensifiers and hedges (진짜, 완전, 약간, 아마, ...), and
        # demonstratives standing in for the topic (그거, 이게, ...).
        "그냥", "근데", "그런데", "그래서", "일단", "아니", "뭔가",
        "진짜", "정말", "완전", "너무", "약간", "솔직히", "아마",
        "그거", "이거", "저거", "그게", "이게", "저게",
    }
)

# A Korean run that starts with an interrogative, or with the stem of "tell
# me" / "teach me", is dropped whole, whatever particle or ending follows it
# (언제쯤이야, 누가요, 어떻게든, 알려주세요, 가르쳐줘): the endings are open-ended,
# the stems are not. It costs the rare content word that shares a stem (왜곡,
# 몇몇, 알려진), on the query side only.
_QUERY_FUNCTION_RUN_PREFIXES = ("언제", "어떻게", "누가", "누구", "어디", "뭐", "무슨", "몇", "왜", "알려", "가르쳐")

# Korean particles and the request and verb endings that glue to a noun
# through 하다 / 되다 / 주다, stripped off the end of a query's Hangul run
# (`_korean_query_stem`): 자동으로 is scored as 자동, 저장돼 as 저장. A run that
# is one of them whole (해주세요, or 에서 after a Latin word as in "main에서")
# leaves nothing. Longest first, so 으로 comes off before 로. A form that
# repeated stripping already reaches is left out (해줘요 is 해줘 then 요).
_QUERY_KOREAN_SUFFIXES = tuple(
    sorted(
        {
            "은", "는", "이", "가", "을", "를", "에", "의", "도", "만", "로", "와", "과", "랑", "요", "좀",
            "으로", "에서", "에게", "한테", "까지", "부터", "처럼", "보다", "이랑", "이나", "마다", "밖에",
            "이면", "이라", "인데", "는데", "은데", "인지", "는지", "은지",
            "해", "해줘", "해주세요", "주세요", "해봐", "해야", "하면", "해서", "하고", "했어", "했는데",
            "하는데", "하자", "할래", "할게", "돼", "됐어", "됨",
        },
        key=lambda suffix: (-len(suffix), suffix),
    )
)

# Japanese and Chinese interrogatives and request fillers, cut out of a
# query's CJK run before it is split into bigrams, so no bigram crosses or
# contains them: 怎么部署 keeps 部署 and loses 怎么 and 么部, and
# どうすればいいですか leaves nothing. Longest first, so 为什么 is cut before
# 什么 and 怎么弄 before 怎么. The topic marker って and "how is it going"
# (なってる) wrap a Japanese question the way "usually" (一般, 通常, 平时) and
# "when" (什么时候, which would otherwise leave 时候 behind) wrap a Chinese one.
_QUERY_FUNCTION_CJK = tuple(
    sorted(
        {
            "どうやって", "どう", "どの", "どれ", "どこ", "いつ", "誰", "何", "なぜ", "なに", "なん",
            "すれば", "ですか", "いい", "教えて", "ください", "って", "なってる", "なっている", "なってます",
            "为什么", "怎么", "怎样", "什么", "哪里", "哪儿", "哪个", "谁", "多少", "几", "吗", "呢",
            "请问", "一下", "怎么弄", "搞", "什么时候", "一般", "通常", "平时",
        },
        key=lambda word: (-len(word), word),
    )
)

# A listed word still scores when the raw query writes it all in capitals or
# capitalized mid-sentence ("WHO?", "ask Will", "CAN logger"): case is the one
# deterministic sign that it names something.
_QUERY_RAW_WORD = re.compile(r"[A-Za-z]+")

_QUERY_SENTENCE_BREAKS = frozenset(".!?:;\n")

_MEMORY_STEM_VOWELS = frozenset("aeiouy")

# After the one plural rule, at most one of these comes off, tried in this
# order; the number is the shortest stem the suffix may leave behind.
_MEMORY_STEM_SUFFIXES = (("ment", 4), ("ing", 3), ("ion", 4), ("ed", 3), ("ly", 4))

def _memory_token_list(
    value: str, *, query: bool = False, kept: frozenset[str] = frozenset(), strip: bool = True
) -> list[str]:
    """Index tokens for recall scoring, with repeats, covering ASCII and CJK text.

    ASCII words of three characters or more are indexed whole. Two-character
    words are indexed unless they are one of the named function words. The old
    >=3 floor made every two-letter technical term unreachable, and the two
    failure modes it produced were opposites: "CI" tokenized to nothing, so the
    no-indexable-tokens fallback handed back the whole store with no exclusion
    reason, while "ci failures" tokenized to {failures}, so every record came
    back no_query_overlap -- including one whose summary began with "CI" and
    carried `ci` as a tag, which the tag bonus could not rescue because the
    query token had already been dropped.

    CJK runs are indexed as the whole run plus its character bigrams: Korean
    particles glue to the noun ("배포는"), so whole-word overlap alone would
    miss "배포" in a query. The previous ASCII-only split tokenized any CJK
    query to the empty set, which excluded every record as no_query_overlap
    and silently emptied recall packs for projects that chat in Korean,
    Japanese, or Chinese. A two-character run is its own only bigram and is
    listed once.

    Accented Latin words ("déploiement") are indexed whole and, beside that,
    accent-folded ("deploiement"), so a query typed with or without accents
    overlaps the same record. Tokens are computed per call and never stored.
    Repeats are kept because relevance counts term frequency and summary length.
    With ``query=True`` the closed lists are left out: words in
    `_QUERY_DROPPED_WORDS` (unless in ``kept``), Korean runs in
    `_QUERY_FUNCTION_RUNS` or starting with `_QUERY_FUNCTION_RUN_PREFIXES`,
    the `_QUERY_KOREAN_SUFFIXES` a Hangul run ends in (`_korean_query_stem`;
    ``strip=False`` keeps the run whole, for `_memory_query_split`'s fallback),
    and `_QUERY_FUNCTION_CJK` cut out of a run before its bigrams are taken.
    Records are always tokenized in full.
    """
    lowered = unicodedata.normalize("NFC", value).lower()
    tokens: list[str] = []
    for word in _MEMORY_WORD_TOKEN.findall(lowered):
        if query and word in _QUERY_DROPPED_WORDS and word not in kept:
            continue
        tokens.append(word)
        if not word.isascii():
            folded = "".join(char for char in unicodedata.normalize("NFKD", word) if not unicodedata.combining(char))
            if len(folded) >= 3:
                tokens.append(folded)
    for token in _MEMORY_SHORT_ASCII_TOKEN.findall(lowered):
        if token not in _MEMORY_SHORT_STOPWORDS and not (query and token in _QUERY_DROPPED_WORDS and token not in kept):
            tokens.append(token)
    for run in _MEMORY_CJK_RUN.findall(lowered):
        if not query:
            segments = [run]
        elif _is_query_function_run(run):
            continue
        elif not strip:
            segments = [run] if all("\uac00" <= char <= "\ud7a3" for char in run) else _cut_cjk_function_words(run)
        elif all("\uac00" <= char <= "\ud7a3" for char in run):
            stem = _korean_query_stem(run)
            segments = [stem] if stem else []
        else:
            segments = _cut_cjk_function_words(run)
        for segment in segments:
            if len(segment) >= 2:
                tokens.append(segment)
            if len(segment) > 2:
                for index in range(len(segment) - 1):
                    tokens.append(segment[index : index + 2])
    return tokens


def _is_query_function_run(run: str) -> bool:
    """A Korean run the query drops whole: listed, or starting with a listed interrogative stem."""
    return run in _QUERY_FUNCTION_RUNS or run.startswith(_QUERY_FUNCTION_RUN_PREFIXES)


def _korean_query_stem(run: str) -> str:
    """A query's Hangul run without the `_QUERY_KOREAN_SUFFIXES` it ends in.

    The longest listed suffix comes off, again and again, while at least two
    syllables stay: 자동으로 -> 자동, 확인해주세요 -> 확인, 메모리에서는 -> 메모리,
    while 경로 and 평가 stay whole. The query then scores the stem -- whole
    when longer than two syllables, and its bigrams -- and `_memory_query_split`
    moves everything else the run indexes to the listed tier. The stem's
    bigrams are a subset of the run's, so within the run the strip adds no
    match: it only moves the suffix-bearing tokens (the inflected run, the
    bigram that crosses into the suffix, the suffix's own bigrams) from
    coverage to ordering, so "배포는 main 머지 후 자동으로 나간다" no longer
    covers 으로 for "메모리 자동으로 저장돼?". The whole stem is the one token
    that can be new, and only a record whose run is that bare stem holds it,
    which already shares its bigrams: an inflected query scores as the bare
    noun would. (A query left with no content falls back as
    `_memory_query_split` says.)

    The suffixes are spelled, not parsed, so a noun of three or more
    syllables that ends in a listed syllable is cut too: 재시도 scores as 재시,
    게이트웨이 as 게이트웨, 응답속도 as 응답속 -- each keeps its other bigrams
    as content and loses its last bigram and its whole-run token to ordering.
    A run that reduces to a stem which is itself a listed suffix leaves
    nothing: 인지도 is 인지 + 도, the same shape as 해야돼 (해야 + 돼).

    Empty when the run is wholly a listed suffix, or when what is left is one
    or is a function run (진짜로 -> 진짜, which `_QUERY_FUNCTION_RUNS` lists).
    """
    stem = run
    while stem not in _QUERY_KOREAN_SUFFIXES:
        suffix = next((suffix for suffix in _QUERY_KOREAN_SUFFIXES if stem.endswith(suffix) and len(stem) - len(suffix) >= 2), "")
        if not suffix:
            break
        stem = stem[: -len(suffix)]
    return "" if stem in _QUERY_KOREAN_SUFFIXES or _is_query_function_run(stem) else stem


def _cut_cjk_function_words(run: str) -> list[str]:
    """The pieces of a CJK run left after cutting out `_QUERY_FUNCTION_CJK` words."""
    pieces: list[str] = []
    current = ""
    index = 0
    while index < len(run):
        word = next((word for word in _QUERY_FUNCTION_CJK if run.startswith(word, index)), "")
        if word:
            if current:
                pieces.append(current)
            current = ""
            index += len(word)
            continue
        current += run[index]
        index += 1
    if current:
        pieces.append(current)
    return pieces


def _kept_listed_words(raw: str) -> frozenset[str]:
    """Listed words the raw query writes all in capitals or capitalized mid-sentence."""
    kept: set[str] = set()
    for match in _QUERY_RAW_WORD.finditer(raw):
        word = match.group()
        lowered = word.lower()
        if lowered not in _QUERY_DROPPED_WORDS:
            continue
        if len(word) >= 2 and word.isupper():
            kept.add(lowered)
            continue
        if word[0].isupper() and word[1:].islower():
            before = raw[: match.start()].rstrip()
            if before and before[-1] not in _QUERY_SENTENCE_BREAKS:
                kept.add(lowered)
    return frozenset(kept)

def _no_content_left(content: list[str]) -> bool:
    """No content token longer than two Latin characters: the fallback's trigger."""
    return all(len(token) <= 2 and token.isascii() for token in content)

def _written_acronyms(raw: str) -> frozenset[str]:
    """Two-letter words the raw query writes all in capitals, lowercased, minus interjections."""
    return frozenset(
        word.lower()
        for word in _QUERY_RAW_WORD.findall(raw)
        if len(word) == 2 and word.isupper() and word.lower() not in _QUERY_CAPITAL_INTERJECTIONS
    )

def _memory_tokens(value: str) -> set[str]:
    """The distinct, unstemmed tokens of `_memory_token_list`."""
    return set(_memory_token_list(value))

def _stem_memory_token(token: str) -> str:
    """Light English suffix stripping, applied alike to a query and a record.

    Only an all-ASCII-letter token of four or more letters changes: CJK runs
    and bigrams, accented words, numbers, paths, and hyphenated or underscored
    compounds pass through as they are. One plural rule (-ies; -sses, -ches,
    -shes, -xes; then a plain -s that is not -ss, -us or -is), then at most one
    of -ment, -ing, -ion, -ed, -ly, then a final e on a word longer than four
    letters: deploy, deploys, deployed, deploying and deployment all become
    `deploy`; release, releases, released and releasing all become `releas`.
    A suffix comes off only when the stem left has a vowel and at least the
    length `_MEMORY_STEM_SUFFIXES` names, which keeps string, thing, apply,
    reply and region whole. After -ing or -ed a doubled final consonant other
    than l, s or z is undoubled (running -> run, committed -> commit).

    It is a stemmer, not a dictionary: some unrelated words meet (news reads
    as new, settings as set), and the recall suite pins that cost.
    """
    if len(token) < 4 or not token.isascii() or not token.isalpha():
        return token
    word = token
    if word.endswith("ies") and len(word) > 4:
        word = word[:-3] + "y"
    elif word.endswith(("sses", "ches", "shes", "xes")):
        word = word[:-2]
    elif word.endswith("s") and not word.endswith(("ss", "us", "is")):
        word = word[:-1]
    for suffix, shortest_stem in _MEMORY_STEM_SUFFIXES:
        if not word.endswith(suffix):
            continue
        stem = word[: -len(suffix)]
        if len(stem) >= shortest_stem and any(char in _MEMORY_STEM_VOWELS for char in stem):
            word = stem
            if suffix in ("ing", "ed") and len(word) >= 4 and word[-1] == word[-2] and word[-1] not in "lsz":
                word = word[:-1]
        break
    if word.endswith("e") and len(word) > 4:
        word = word[:-1]
    return word

def _memory_index_terms(value: str) -> list[str]:
    """`_memory_token_list` with each token stemmed: what relevance compares."""
    return [_stem_memory_token(token) for token in _memory_token_list(value)]

def query_names_record_topic(record: Mapping[str, object], query: str) -> bool:
    """A stemmed query term is one of the record's declared topic words.

    The topic words are the parts of its subject slug and its tags: the words
    the saver chose to name it by, not every word its summary happens to use.
    """
    terms = {_stem_memory_token(token) for token in _memory_query_split(query)[0]}
    if not terms:
        return False
    topic = " ".join([record_subject(record).replace("-", " "), *_normalize_tags(record.get("tags", []))])
    return bool(terms & set(_memory_index_terms(topic)))

def _record_staleness(
    record: dict[str, Any],
    *,
    now: datetime | None = None,
    due_soon_days: int | None = None,
) -> dict[str, object]:
    """The one freshness verdict: TTL, review-due date, and source evidence.

    The TTL half is decided by the bundle classifier, the single source of
    truth for what "expired" means: it reads naive timestamps as UTC, where
    the local ``_parse_utc`` would read them as host-local time and move the
    verdict by up to +/-14 hours depending on where the host happens to be.

    The review-due half reads ``review_due_at`` and the older ``stale_after``
    spelling of the same date, taking whichever comes first, so records
    written before the field was named keep their deadline and a record with
    only one spelling edited cannot read as fresh.

    The source half compares the digest recorded at capture against the cited
    local file as it reads now. It only ever makes a record less trusted: a
    moved source is ``stale``, an unreadable one is ``unknown``, and neither
    can turn into ``fresh``. Every input is stored metadata plus the caller's
    ``now`` plus locally observable bytes, so the verdict is reproducible.

    The fourth state is ``open``: a record a person marked unresolved
    (``staleness.resolution == "open"``) whose review deadline has passed.
    It is not ``stale`` -- nobody claimed it was decided, so there is nothing
    to re-confirm -- and it is delivered with its age (``open_days``) rather
    than held back. Only a confirm or a correct writes ``resolved``; no
    timeout ever promotes an open record to a fact. It still has a ceiling:
    ``open_expires_at`` (capture plus ``open_max_days``) makes it
    ``expired/unresolved_expired``, so "open" cannot become "forever". A
    changed or unreadable source still outranks ``open``, because evidence
    that moved is not the same as an answer that has not arrived. A record
    that is not open gets the verdict it always got; ``resolution`` is ""
    and ``open_days`` is 0 for it.
    """
    now = now if now is not None else datetime.now(timezone.utc)
    ttl = record.get("ttl", {}) if isinstance(record.get("ttl"), dict) else {}
    staleness = record.get("staleness", {}) if isinstance(record.get("staleness"), dict) else {}
    expires_at = str(ttl.get("expires_at", ""))
    stale_after = str(staleness.get("stale_after", ""))
    review_due_at = _earliest_deadline(str(staleness.get("review_due_at", "") or ""), stale_after)
    source_state = _source_evidence_state(record)
    resolution = _record_resolution(staleness)
    is_open = resolution == "open"
    fields = {
        "stale_after": stale_after,
        "review_due_at": review_due_at,
        "expires_at": expires_at,
        "source_state": source_state,
        "resolution": resolution,
        "open_days": _open_days(staleness, now=now) if is_open else 0,
    }
    if _classify_record_expiry(record, now=now) == "expired":
        return {"state": "expired", "reason": "retention_expired", **fields}
    open_ceiling = _parse_utc_naive_as_utc(str(staleness.get("open_expires_at", "") or "")) if is_open else None
    if open_ceiling is not None and open_ceiling <= now:
        return {"state": "expired", "reason": "unresolved_expired", **fields}
    deadline = _parse_utc_naive_as_utc(review_due_at)
    if deadline and deadline <= now and not is_open:
        return {"state": "stale", "reason": "review_due", **fields}
    if source_state == "changed":
        return {"state": "stale", "reason": "source_changed", **fields}
    if source_state == "unreadable":
        return {"state": "unknown", "reason": "source_unreadable", **fields}
    if deadline and deadline <= now and is_open:
        return {"state": "open", "reason": "unresolved", **fields}
    # Still fresh and still eligible below here: the record delivers exactly
    # as before. The reason is the advance notice recall packs turn into a
    # warning, so a deadline stops being a surprise discovered only after the
    # record has already left every pack. Expiry outranks review-due when both
    # windows overlap: a passed TTL is terminal, a passed review date is not.
    # Naive TTL timestamps read as UTC, matching the expiry classifier that
    # decides the terminal verdict above; `_parse_utc` would read them as
    # host-local and move this window by up to +/-14 hours.
    expiry = _parse_utc_naive_as_utc(expires_at)
    expiry_window = due_soon_days if due_soon_days is not None else _EXPIRES_SOON_DAYS
    # A notice window longer than half the record's own life is not advance
    # notice, it is a permanent banner: a 7-day volatile record would warn
    # from the moment it was approved. Scale the window down to half the
    # record's lifespan (never below one day) so short-lived records warn
    # near the end, which is when the warning means something. The span
    # comes from ttl_days when there is one, else from the distance between
    # creation and the absolute expiry date -- an absolute two-day deadline
    # must not warn from birth either.
    ttl_days_value = ttl.get("ttl_days")
    span_days: int | None = None
    if isinstance(ttl_days_value, int) and not isinstance(ttl_days_value, bool) and ttl_days_value > 0:
        span_days = ttl_days_value
    elif expiry is not None:
        created = _parse_utc_naive_as_utc(str(record.get("created_at", "") or ""))
        if created is not None and expiry > created:
            span_days = max(int((expiry - created).total_seconds() // 86400), 1)
    if span_days is not None:
        expiry_window = min(expiry_window, max(span_days // 2, 1))
    if expiry and expiry - now <= timedelta(days=expiry_window):
        return {"state": "fresh", "reason": "expires_soon", **fields}
    if deadline and deadline - now <= timedelta(days=due_soon_days if due_soon_days is not None else _REVIEW_DUE_SOON_DAYS):
        return {"state": "fresh", "reason": "review_due_soon", **fields}
    return {"state": "fresh", "reason": "", **fields}

MEMORY_RESOLUTIONS = ("open", "resolved")

def _record_resolution(staleness: Mapping[str, object]) -> str:
    """``open`` | ``resolved`` | "" -- only the exact stored spellings count.

    Fail closed: any other value reads as an ordinary record, never as open,
    so a typo cannot exempt a record from its review deadline.
    """
    value = str(staleness.get("resolution", "") or "")
    return value if value in MEMORY_RESOLUTIONS else ""

def _open_days(staleness: Mapping[str, object], *, now: datetime) -> int:
    """Whole days since ``open_since``; 0 when absent, unreadable, or future."""
    since = _parse_utc_naive_as_utc(str(staleness.get("open_since", "") or ""))
    if since is None or since > now:
        return 0
    return int((now - since).total_seconds() // 86400)

def _earliest_deadline(*values: str) -> str:
    """The soonest parseable deadline among equivalent spellings, fail-closed.

    ``review_due_at`` and ``stale_after`` are two names for one date, so they
    normally agree. When something edits only one of them they must not cancel
    each other out: whichever deadline has already passed decides, so a
    half-updated record reads as due for review rather than as fresh.
    """
    best_value = ""
    best_time: datetime | None = None
    for value in values:
        if not value:
            continue
        if not best_value:
            best_value = value
        parsed = _parse_utc_naive_as_utc(value)
        if parsed is not None and (best_time is None or parsed < best_time):
            best_time, best_value = parsed, value
    return best_value

def _local_source_digest(source_ref: str) -> str:
    """SHA-256 of a local file, or "" when it cannot be digested here."""
    if not source_ref:
        return ""
    try:
        path = Path(source_ref)
        if not path.is_absolute() or not path.is_file() or path.stat().st_size > _SOURCE_EVIDENCE_MAX_BYTES:
            return ""
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except (OSError, ValueError):
        # Unreadable, gone, a directory, or a path this platform rejects. The
        # caller turns an empty digest into `unreadable`, never into `fresh`.
        return ""

def _source_evidence_state(record: dict[str, Any]) -> str:
    """"" (no evidence recorded) | unchanged | changed | unreadable."""
    evidence = record.get("source_evidence")
    if not isinstance(evidence, dict):
        return ""
    recorded = str(evidence.get("sha256", "") or "")
    if not recorded:
        return ""
    current = _local_source_digest(str(evidence.get("path", "") or ""))
    if not current:
        return "unreadable"
    return "unchanged" if current == recorded else "changed"

MAX_RETENTION_DAYS = 36500

_EPISODE_DEFAULT_TTL_DAYS = 30

_REVIEW_DEFAULT_DAYS = 90

# The open ceiling: an unresolved record is still delivered after its review
# deadline, but a question nobody answers for a year is not open, it is
# abandoned. Past capture + open_max_days it expires as `unresolved_expired`.
_OPEN_MAX_DAYS = 365

# How often the provider may ask about the same open record: once when the
# review deadline passes, then at most every open_ask_days. "Still open" is
# an answer that resets this clock; it never changes the record.
_OPEN_ASK_DAYS = 14

_MEMORY_CADENCE_DEFAULTS = {
    "stale_after_days_default": _REVIEW_DEFAULT_DAYS,
    "episode_ttl_days": _EPISODE_DEFAULT_TTL_DAYS,
    "due_soon_days": _REVIEW_DUE_SOON_DAYS,
    "open_max_days": _OPEN_MAX_DAYS,
    "open_ask_days": _OPEN_ASK_DAYS,
}

def _parse_utc(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return strict_fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None

def _normalize_tags(values: Any, *, redact_sensitive: bool = True) -> list[str]:
    if not isinstance(values, (list, tuple)):
        return []
    tags: list[str] = []
    seen: set[str] = set()
    for value in values:
        raw_tag = unicodedata.normalize("NFC", str(value)).strip()
        if not raw_tag:
            continue
        if raw_tag == "[redacted]":
            tag = raw_tag
        elif redact_sensitive and contains_credential_like_material(raw_tag):
            tag = "[redacted]"
        else:
            tag = raw_tag.lower()
            if not _SAFE_TAG.match(tag):
                continue
        if tag not in seen:
            tags.append(tag)
            seen.add(tag)
    return tags[:12]

def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if str(item)]

def _redacted_metadata_label(value: Any) -> str:
    text = str(value or "")
    return "redacted" if contains_credential_like_material(text) else text

def _redact_nested_metadata(value: Any) -> Any:
    if isinstance(value, str):
        return _redact_admitted_text(value)
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for index, (key, nested) in enumerate(value.items()):
            safe_key = _redact_admitted_text(str(key))
            if safe_key in sanitized:
                safe_key = f"redacted_{index}"
            sanitized[safe_key] = _redact_nested_metadata(nested)
        return sanitized
    if isinstance(value, (list, tuple)):
        return [_redact_nested_metadata(nested) for nested in value]
    return value

def _redact_admitted_text(value: str) -> str:
    if contains_credential_like_material(value):
        return "[redacted]"
    return value[:500]

def _normalize_scope(value: Any) -> dict[str, str]:
    if isinstance(value, dict):
        kind = str(value.get("kind", "project") or "project")
        ref = str(value.get("ref", "default") or "default")
        return _scope(kind, ref)
    if isinstance(value, str) and value:
        return _scope("project", value)
    return _scope("project", "default")

def _scope(kind: str, ref: str) -> dict[str, str]:
    return {"kind": kind, "ref": ref}

MEMORY_SCOPE_SCHEMA_VERSION = _V2_MEMORY_SCOPE_SCHEMA_VERSION

LEGACY_MEMORY_SCOPE_SCHEMA_VERSION = "omh_memory_scope/v1"

PROJECT_MEMORY_RECORD_SCHEMA_VERSION = _V2_PROJECT_MEMORY_RECORD_SCHEMA_VERSION

LEGACY_PROJECT_MEMORY_RECORD_SCHEMA_VERSION = "project_memory_record/v1"

_INSPECTABLE_STALE_REASONS = {"stale_review_required", "source_changed", "source_unverifiable"}


# Shared recall API also re-exported by the existing control-plane facade.
__all__ = [
    "LEGACY_MEMORY_SCOPE_SCHEMA_VERSION",
    "LEGACY_PROJECT_MEMORY_RECORD_SCHEMA_VERSION",
    "MEMORY_SCOPE_SCHEMA_VERSION",
    "PROJECT_MEMORY_RECORD_SCHEMA_VERSION",
    "_INSPECTABLE_STALE_REASONS",
    "ADVISORY_FRESHNESS_REASONS",
    "DEFAULT_MEMORY_ATTENTION_TIER",
    "MAX_RETENTION_DAYS",
    "MEMORY_SUBJECT_PATTERN",
    "MEMORY_ATTENTION_TIERS",
    "MEMORY_RESOLUTIONS",
    "PROJECT_MEMORY_RECALL_PACK_SCHEMA_VERSION",
    "_ADMISSION_VERACITY_DEFAULT_PCT",
    "_ADMISSION_VERACITY_WEIGHT_PCT",
    "_ADVISORY_NEXT_ACTIONS",
    "_AGE_TIER_BOUNDS_DAYS",
    "_AGE_TIER_WEIGHTS",
    "_DEFAULT_PERSPECTIVE_OBSERVER",
    "_DUE_SOON_NEXT_ACTION",
    "_EPISODE_DEFAULT_TTL_DAYS",
    "_EXPIRES_SOON_DAYS",
    "_EXPIRES_SOON_NEXT_ACTION",
    "_FRESHNESS_NEXT_ACTION",
    "_FRESHNESS_REASON_TEXT",
    "_FRESHNESS_WARNING_LIMIT",
    "_MEMORY_ATTENTION_RANK",
    "_MEMORY_CADENCE_DEFAULTS",
    "_MEMORY_CADENCE_MAX",
    "_MEMORY_CJK_RUN",
    "_MEMORY_PINS_LIMIT",
    "_MEMORY_SHORT_ASCII_TOKEN",
    "_MEMORY_SHORT_STOPWORDS",
    "_MEMORY_WORD_TOKEN",
    "_OPEN_ASK_DAYS",
    "_OPEN_MAX_DAYS",
    "_RECALL_BM25_B",
    "_RECALL_BM25_K1",
    "_RECALL_BM25_RECORD_TYPE_WEIGHT",
    "_RECALL_BM25_TAG_WEIGHT",
    "_RECALL_COMMON_TERM_MIN_CANDIDATES",
    "_RECALL_COMMON_TERM_SHARE_PCT",
    "_RECALL_RRF_K",
    "_RECALL_RRF_WEIGHTS",
    "_REVIEW_DEFAULT_DAYS",
    "_REVIEW_DUE_SOON_DAYS",
    "_RECALL_SCORE_SCALE",
    "_TEMPORAL_RELEVANCE_BANDS",
    "_QUERY_FUNCTION_RUNS",
    "_QUERY_CHAT_FILLERS",
    "_QUERY_DROPPED_WORDS",
    "_QUERY_FUNCTION_RUN_PREFIXES",
    "_QUERY_FUNCTION_CJK",
    "_QUERY_FUNCTION_WORDS",
    "_QUERY_KOREAN_SUFFIXES",
    "_SAFE_TAG",
    "_SOURCE_EVIDENCE_MAX_BYTES",
    "_TEMPORAL_QUERY_CUES",
    "_TEMPORAL_QUERY_PHRASES",
    "_age_tier",
    "_attach_recall_ranking",
    "_attention_disclosure",
    "_cadence_value",
    "_competition_ranks",
    "_earliest_deadline",
    "_empty_recall_pack",
    "_freshness_warnings",
    "_local_source_digest",
    "_memory_index_terms",
    "_memory_query_tokens",
    "_memory_relevance",
    "_memory_relevance_scores",
    "MemoryRelevance",
    "_term_contributions",
    "_store_common_terms",
    "_memory_query_split",
    "_kept_listed_words",
    "_cut_cjk_function_words",
    "_korean_query_stem",
    "_memory_token_list",
    "_memory_tokens",
    "_normalize_evaluator_timestamps",
    "_normalize_scope",
    "_normalize_tags",
    "_open_days",
    "_parse_utc",
    "_parse_utc_naive_as_utc",
    "_perspective_projection",
    "_ranking_field",
    "_ranking_flag",
    "_recall_evidence_fields",
    "_recall_exclusion",
    "_recall_item",
    "_recall_query_intent",
    "_record_attention_tier",
    "_record_perspective_matches",
    "_record_resolution",
    "_record_staleness",
    "_redact_admitted_text",
    "_redact_nested_metadata",
    "_redacted_metadata_label",
    "_replay_evaluation",
    "_resolve_query_intent",
    "_retention_class",
    "_scope",
    "_source_evidence_state",
    "_stem_memory_token",
    "_string_list",
    "_usage_bucket",
    "freshness_reason_detail",
    "memory_summary_terms",
    "normalize_memory_attention_tier",
    "normalize_memory_subject",
    "open_resolution_marker",
    "record_attention_tier",
    "newest_record",
    "record_subject",
    "recall_pack_policy",
]
