"""Lightweight bitemporal entity graph for OMH memory (stdlib only).

Maintains a disposable, self-healing SQLite graph store at
``<memory_dir>/graph.sqlite`` that indexes normalized entities and bitemporal
state-transition edges extracted deterministically (zero LLM calls) from
reviewed memory records or explicit structured triples.

Governance and safety guarantees:
- Strict scope isolation: every entity and edge is bound to a canonical
  ``scope_key`` (``<kind>:<ref>``) and queries never cross scope boundaries.
  Scoped rebuilds delete only the requested ``scope_keys`` and never wipe
  other projects' graph data.
- Full-text credential exclusion: ``contains_credential_like_material`` screens
  the full text before any entity or edge is extracted, plus per-token checks.
- Symlink safety: ``memory_dir``, ``graph.sqlite``, ``-wal``, ``-shm``, and
  ``-journal`` are lstat-checked before every open, mkdir, chmod, or write;
  symlinks and junctions fail closed with ``OSError(ELOOP)``.
- Read-only discipline: ``no_disk_writes=True`` refuses warm ``-wal``/``-journal``
  sidecars (returning empty without creating ``-shm``) and opens clean stores
  via ``sqlite_readonly.connect_readonly(..., immutable=True)``.
- Self-healing without data loss on contention: ``sqlite3.OperationalError``
  (e.g., locked/busy DB) NEVER unlinks an active database; only true file
  corruption (``sqlite3.DatabaseError`` that is not ``OperationalError``) is
  rebuilt during writable operations.
- Bitemporal correctness: canonical microsecond UTC timestamps avoid same-second
  ``[T, T)`` collapse, malformed timestamps fail closed (never silently fall back
  to ``utc_now()``), and out-of-order inserts split enclosing intervals cleanly
  without overlapping conflicting edges.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timezone
import errno
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import stat
from typing import Any, NamedTuple

from .hermes_memory import _parse_expires_at
from .memory_governance import contains_credential_like_material
from .memory_principals import principal_recall_decision
from .memory_store_io import (
    _is_link_stat,
    _store_refusal,
    ensure_private_dir,
)
from .sqlite_readonly import connect_readonly

GRAPH_SCHEMA_VERSION = "omh_memory_graph/v1"
GRAPH_DB_FILENAME = "graph.sqlite"
GRAPH_BUSY_TIMEOUT_MS = 500
_GRAPH_SIDECAR_SUFFIXES = ("", "-wal", "-shm", "-journal")

VALID_RELATIONS = (
    "uses",
    "replaced_with",
    "depends_on",
    "owned_by",
    "deployed_to",
    "configured_as",
    "decided",
)
_VALID_RELATION_SET = frozenset(VALID_RELATIONS)

# Entity token pattern for English, kebab/snake/dotted identifiers, paths, and CJK/Korean nouns.
# Only the Latin branch needs case folding. Applying IGNORECASE to a
# combined range makes the regex compiler visit every Hangul and Han
# code point for each occurrence of a token in the relation grammar.
_ASCII_ENTITY_TOKEN = r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,79}"
_CJK_CHAR = r"(?-i:[가-힣\u4e00-\u9fff])"
_ENTITY_TOKEN = rf"(?:[A-Za-z0-9]|{_CJK_CHAR})(?:[A-Za-z0-9_.:/-]|{_CJK_CHAR}){{0,79}}"

_PATH_ENTITY_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+(?:\.[A-Za-z0-9]{1,12})?(?![A-Za-z0-9_.-])"
)
_FILE_EXT_RE = re.compile(
    r"(?<![A-Za-z0-9_/-])[A-Za-z0-9_.-]+\.(?:py|ts|tsx|js|jsx|go|rs|java|kt|rb|yaml|yml|json|toml|sql|md|sh|tf|hcl)(?![A-Za-z0-9_-])",
    re.IGNORECASE,
)
_IDENT_ENTITY_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])[A-Za-z][A-Za-z0-9]*(?:[-_.][A-Za-z0-9]+)+(?![A-Za-z0-9_.-])"
)
_CAMEL_OR_ACRONYM_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:[A-Z][a-z]+[A-Z][A-Za-z0-9]*|[A-Z]{2,}[0-9]*[A-Za-z0-9]*)(?![A-Za-z0-9])"
)
_PROPER_NAME_RE = re.compile(r"(?<![A-Za-z0-9_-])[A-Z][a-z]{2,31}(?![A-Za-z0-9_-])")
_CJK_NOUN_RE = re.compile(r"[가-힣\u4e00-\u9fff]{2,24}")
_MIXED_CJK_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*[가-힣]+")

# Additional secret-shape checks layered on top of memory_governance.contains_credential_like_material.
_SECRET_TOKEN_RE = re.compile(
    r"(?i)^(?:sk-[a-z0-9_-]{8,}|gh[pousr]_[a-z0-9]{10,}|akia[0-9a-z]{12,}|xox[baprs]-[a-z0-9-]{8,}|eyj[a-z0-9_-]{10,}|[0-9a-f]{32,})$"
)
_CREDENTIAL_KEY_WORDS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "api_key",
        "apikey",
        "access_token",
        "refresh_token",
        "auth_token",
        "private_key",
        "bearer",
        "credential",
        "credentials",
        "token",
    }
)

_CREDENTIAL_PREFIXES = tuple(word + sep for word in _CREDENTIAL_KEY_WORDS for sep in ("=", ":"))

_ENGLISH_STOPWORDS = frozenset(
    {
        "a", "an", "the", "and", "or", "but", "for", "nor", "not", "with", "from", "into",
        "onto", "over", "under", "about", "after", "before", "between", "through", "during",
        "without", "within", "along", "across", "using", "used", "use", "uses", "is", "are",
        "was", "were", "be", "been", "being", "has", "have", "had", "do", "does", "did",
        "will", "would", "shall", "should", "can", "could", "may", "might", "must", "this",
        "that", "these", "those", "here", "there", "where", "when", "what", "which", "who",
        "whom", "whose", "why", "how", "all", "any", "both", "each", "few", "more", "most",
        "other", "some", "such", "only", "own", "same", "so", "than", "too", "very", "just",
        "now", "then", "also", "still", "always", "never", "default", "defaults", "prefer",
        "prefers", "preferred", "keep", "keeps", "kept", "note", "notes", "fact", "lesson",
        "decision", "procedure", "episode", "remember", "update", "updated", "switch",
        "switched", "migrate", "migrated", "move", "moved", "replace", "replaced", "change",
        "changed", "set", "configured", "deployed", "hosted", "owned", "managed", "maintained",
        "depends", "depend", "requires", "require", "decided", "decide", "chose", "chosen",
        "agreed", "project", "service", "system", "team", "user", "session", "memory",
        "record", "records", "as", "of", "on", "in", "at", "to", "by", "up", "out", "off",
        "we", "our", "us", "they", "their", "them", "it", "its", "he", "she", "his", "her",
        "you", "your", "i", "my", "me",
    }
)

_KOREAN_PARTICLES = (
    "에서는", "으로는", "에서도", "으로도", "에서", "으로", "부터", "까지", "에게", "한테",
    "처럼", "보다", "하고", "이랑", "랑", "은", "는", "이", "가", "을", "를", "로",
    "의", "와", "과", "도", "만", "에",
)

_KOREAN_STOPWORDS = frozenset(
    {
        "사용", "채택", "적용", "전환", "교체", "대체", "의존", "연동", "연결", "필요",
        "담당", "관리", "소유", "배포", "호스팅", "운영", "설정", "고정", "지정", "결정",
        "확정", "실행", "유지", "작성", "해결", "방법", "절차", "위치", "규칙", "알려줘",
        "어디", "무엇", "어떻게", "현재", "최근", "이전", "기존", "새로운", "모든", "항상",
        "절대", "한다", "했다", "된다", "됐다", "이다", "있다", "없다", "사용한다", "쓴다",
        "씁니다", "합니다", "됩니다", "입니다", "관련", "기반", "통해", "위한", "대한",
    }
)

# Deterministic English & Korean relation extraction rules.
_DIRECT_RELATION_SOURCES: tuple[tuple[str, str], ...] = (
    (
        "replaced_with",
        rf"(?i)(?P<src>{_ENTITY_TOKEN})\s+(?:was\s+|is\s+|has\s+been\s+)?(?:replaced\s+(?:with|by)|superseded\s+by)\s+(?P<dst>{_ENTITY_TOKEN})",
    ),
    (
        "replaced_with",
        rf"(?P<src>{_ENTITY_TOKEN})\s+(?P<dst>{_ENTITY_TOKEN})(?:으로|로)?\s*(?:교체|대체|마이그레이션)",
    ),
    (
        "uses",
        rf"(?i)(?P<src>{_ENTITY_TOKEN})\s+(?:now\s+)?(?:uses|using|runs\s+on|built\s+with|switched\s+to|migrated\s+to|moved\s+to)\s+(?P<dst>{_ENTITY_TOKEN})",
    ),
    (
        "uses",
        rf"(?P<src>{_ENTITY_TOKEN})\s+(?P<dst>{_ENTITY_TOKEN})(?:을|를|으로|로)?\s*(?:사용|채택|적용|전환|쓴다|씁니다)",
    ),
    (
        "depends_on",
        rf"(?i)(?P<src>{_ENTITY_TOKEN})\s+(?:depends\s+on|requires|calls|reads\s+from|writes\s+to|connects\s+to|integrates\s+with|backed\s+by)\s+(?P<dst>{_ENTITY_TOKEN})",
    ),
    (
        "depends_on",
        rf"(?P<src>{_ENTITY_TOKEN})\s+(?P<dst>{_ENTITY_TOKEN})(?:에|을|를)?\s*(?:의존|연동|연결)",
    ),
    (
        "owned_by",
        rf"(?i)(?P<src>{_ENTITY_TOKEN})\s+(?:is\s+|now\s+)?(?:owned\s+by|maintained\s+by|managed\s+by|led\s+by)\s+(?P<dst>{_ENTITY_TOKEN})",
    ),
    (
        "owned_by",
        rf"(?P<src>{_ENTITY_TOKEN})\s+(?P<dst>{_ENTITY_TOKEN})(?:이|가)?\s*(?:담당|관리|소유)",
    ),
    (
        "deployed_to",
        rf"(?i)(?P<src>{_ENTITY_TOKEN})\s+(?:is\s+|gets\s+|now\s+)?(?:deployed\s+to|hosted\s+on|running\s+on|runs\s+in|ships\s+to)\s+(?P<dst>{_ENTITY_TOKEN})",
    ),
    (
        "deployed_to",
        rf"(?P<src>{_ENTITY_TOKEN})\s+(?P<dst>{_ENTITY_TOKEN})(?:에|으로|로)?\s*(?:배포|호스팅|운영)",
    ),
    (
        "configured_as",
        rf"(?i)(?P<src>{_ENTITY_TOKEN})\s+(?:is\s+|now\s+)?(?:configured\s+as|configured\s+to|set\s+to|defaults\s+to|pinned\s+to)\s+(?P<dst>{_ENTITY_TOKEN})",
    ),
    (
        "configured_as",
        rf"(?P<src>{_ENTITY_TOKEN})\s+(?P<dst>{_ENTITY_TOKEN})(?:으로|로)?\s*(?:설정|고정|지정)",
    ),
    (
        "decided",
        rf"(?i)(?P<src>{_ENTITY_TOKEN})\s+(?:decided\s+(?:on|to\s+use)|chose|selected|standardized\s+on)\s+(?P<dst>{_ENTITY_TOKEN})",
    ),
    (
        "decided",
        rf"(?P<src>{_ENTITY_TOKEN})\s+(?P<dst>{_ENTITY_TOKEN})(?:으로|로)?\s*(?:결정|확정)",
    ),
)

_KV_CONFIG_RE = re.compile(
    r"(?<![A-Za-z0-9_./:-])(?P<src>[A-Za-z][A-Za-z0-9_.-]{2,48})\s*=\s*(?P<dst>[A-Za-z0-9_.:/-]{1,48})(?![A-Za-z0-9_./:-])"
)


class _RelationPatterns(NamedTuple):
    switch_from_to: re.Pattern[str]
    replace_with: re.Pattern[str]
    owner_active: re.Pattern[str]
    direct: tuple[tuple[str, re.Pattern[str]], ...]
    decided_bare: re.Pattern[str]


@lru_cache(maxsize=1)
def _relation_patterns() -> _RelationPatterns:
    # Keep compilation off the plugin registration path. An ASCII input
    # cannot match a Han or Hangul entity, so it needs no wide ranges.
    return _compile_relation_patterns(_ASCII_ENTITY_TOKEN)


@lru_cache(maxsize=1)
def _unicode_relation_patterns() -> _RelationPatterns:
    return _compile_relation_patterns(_ENTITY_TOKEN)


def _compile_relation_patterns(token: str) -> _RelationPatterns:
    return _RelationPatterns(
        switch_from_to=re.compile(
            rf"(?i)\b(?:switched|migrated|moved)\s+(?P<src>{token})\s+from\s+(?P<old>{token})\s+to\s+(?P<new>{token})"
        ),
        replace_with=re.compile(
            rf"(?i)\b(?:replace|replaced|replacing)\s+(?P<old>{token})\s+(?:with|by)\s+(?P<new>{token})"
        ),
        owner_active=re.compile(
            rf"(?i)(?P<owner>{token})\s+(?:owns|maintains|manages)\s+(?P<src>{token})"
        ),
        direct=tuple((relation, re.compile(source.replace(_ENTITY_TOKEN, token))) for relation, source in _DIRECT_RELATION_SOURCES),
        decided_bare=re.compile(
            rf"(?i)\b(?:decided|decision|chose|agreed)\s+(?:to\s+)?(?:use\s+|adopt\s+|keep\s+)?(?P<dst>{token})"
        ),
    )


def graph_db_path(memory_dir: Path | str) -> Path:
    """Path to the disposable bitemporal entity graph SQLite database."""
    return Path(memory_dir).expanduser() / GRAPH_DB_FILENAME


def scope_key_for_scope(scope: Mapping[str, Any] | None) -> str:
    """Canonical ``<kind>:<ref>`` scope key, or empty string when invalid."""
    if not isinstance(scope, Mapping):
        return ""
    kind = str(scope.get("kind", "") or "").strip()
    ref = str(scope.get("ref", "") or "").strip()
    if not kind or not ref:
        return ""
    return f"{kind}:{ref}"


def scope_key_for_record(record: Mapping[str, Any]) -> str:
    """Canonical scope key for a reviewed project-memory record."""
    return scope_key_for_scope(record.get("scope") if isinstance(record.get("scope"), Mapping) else None)


def _strip_korean_particle(token: str) -> str:
    cleaned = token.strip()
    for particle in _KOREAN_PARTICLES:
        if cleaned.endswith(particle) and len(cleaned) - len(particle) >= 2:
            stem = cleaned[: -len(particle)]
            if stem and stem[-1].isalnum():
                return stem
    return cleaned


def is_credential_like_token(token: str) -> bool:
    """True when ``token`` resembles a credential, secret key, or token material."""
    raw = str(token or "").strip()
    if not raw:
        return False
    if contains_credential_like_material(raw):
        return True
    if _SECRET_TOKEN_RE.match(raw):
        return True
    lowered = raw.lower()
    if lowered in _CREDENTIAL_KEY_WORDS:
        return True
    return lowered.startswith(_CREDENTIAL_PREFIXES)


def normalize_entity_name(raw: str) -> str:
    """Normalize an entity mention to a canonical lowercase identifier."""
    text = str(raw or "").strip()
    text = text.lstrip(" \t\r\n`'\"([{<,;:!?").rstrip(" \t\r\n`'\"()[]{}<>,;:.!?")
    if not text:
        return ""
    if is_credential_like_token(text):
        return ""
    text = _strip_korean_particle(text)
    text = text.lstrip(" \t\r\n`'\"([{<,;:!?").rstrip(" \t\r\n`'\"()[]{}<>,;:.!?")
    if not text or len(text) < 2 or len(text) > 80:
        return ""
    if is_credential_like_token(text):
        return ""
    lowered = text.lower()
    if lowered in _ENGLISH_STOPWORDS or lowered in _KOREAN_STOPWORDS:
        return ""
    if lowered.isdigit():
        return ""
    return lowered


def _entity_id(scope_key: str, canonical_name: str) -> str:
    digest = hashlib.sha256(f"{scope_key}\0{canonical_name}".encode("utf-8")).hexdigest()[:16]
    return f"ent_{digest}"


def _edge_id(
    scope_key: str,
    src_entity: str,
    relation: str,
    dst_entity: str,
    record_id: str,
    valid_from: str,
) -> str:
    payload = f"{scope_key}\0{src_entity}\0{relation}\0{dst_entity}\0{record_id}\0{valid_from}"
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    return f"edge_{digest}"


def _format_utc_microseconds(dt: datetime) -> str:
    utc_dt = dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_timestamp(value: str | datetime | None) -> str | None:
    """Parse an ISO timestamp or datetime into canonical fixed-width UTC ``YYYY-MM-DDTHH:MM:SS.ffffffZ``.

    Delegates string parsing to ``hermes_memory._parse_expires_at`` (which enforces
    ``strict_fromisoformat`` hour-24 refusal and naive-as-UTC semantics). Returns
    ``None`` when ``value`` is missing or malformed (never falls back to ``utc_now()``).
    Fixed-width 6-digit microseconds guarantee exact lexicographical ordering in SQLite
    and preserve subsecond transitions without collapsing into ``[T, T)`` intervals.
    """
    if isinstance(value, datetime):
        return _format_utc_microseconds(value)
    if value is None:
        return None
    dt, _reason = _parse_expires_at(value)
    if dt is None:
        return None
    return _format_utc_microseconds(dt)


def _now_timestamp() -> str:
    return _format_utc_microseconds(datetime.now(timezone.utc))


def normalize_timestamp(value: str | datetime | None, *, default: str | None = None) -> str:
    """Normalize an ISO timestamp or datetime, raising ``ValueError`` when explicitly malformed."""
    if value is None:
        return default if default is not None else _now_timestamp()
    parsed = parse_timestamp(value)
    if parsed is None:
        raise ValueError(f"invalid ISO timestamp: {value!r}")
    return parsed


def extract_entities_from_text(
    text: str,
    *,
    tags: Sequence[str] = (),
    subject: str = "",
) -> list[tuple[str, str]]:
    """Deterministically extract ``(canonical_name, entity_type)`` pairs without any LLM.

    Full-text credential screening runs first: if ``text`` contains credential-like
    material (including multi-token forms such as ``password = ...``), extraction
    skips the text completely.
    """
    source_text = str(text or "")
    if contains_credential_like_material(source_text):
        return []

    entities: dict[str, str] = {}

    def _add(raw_name: str, entity_type: str) -> None:
        if contains_credential_like_material(raw_name):
            return
        name = normalize_entity_name(raw_name)
        if not name:
            return
        if name not in entities:
            entities[name] = entity_type

    if subject:
        _add(subject, "subject")

    for tag in tags:
        _add(str(tag), "tag")

    scrubbed_tokens: list[str] = []
    for part in source_text.split():
        if is_credential_like_token(part.strip(",.;:()[]{}\"'")):
            continue
        scrubbed_tokens.append(part)
    safe_text = " ".join(scrubbed_tokens)

    for match in _PATH_ENTITY_RE.finditer(safe_text):
        _add(match.group(0), "path")
    for match in _FILE_EXT_RE.finditer(safe_text):
        _add(match.group(0), "path")
    for match in _IDENT_ENTITY_RE.finditer(safe_text):
        _add(match.group(0), "identifier")
    for match in _CAMEL_OR_ACRONYM_RE.finditer(safe_text):
        _add(match.group(0), "component")
    for match in _PROPER_NAME_RE.finditer(safe_text):
        _add(match.group(0), "proper_name")
    for match in _MIXED_CJK_TOKEN_RE.finditer(safe_text):
        _add(match.group(0), "identifier")
    for match in _CJK_NOUN_RE.finditer(safe_text):
        _add(match.group(0), "concept")

    return list(entities.items())


def extract_relations_from_text(
    text: str,
    *,
    subject: str = "",
    triples: Sequence[tuple[str, str, str]] | None = None,
) -> list[tuple[str, str, str]]:
    """Deterministically extract ``(src_entity, relation, dst_entity)`` triples.

    Accepts optional structured ``triples`` alongside zero-LLM text extraction.
    Full-text credential screening skips any text containing credential-like
    material before pattern matching; structured triple endpoints are also screened.
    """
    source_text = str(text or "")
    results: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()

    def _emit(raw_src: str, relation: str, raw_dst: str) -> None:
        rel = str(relation or "").strip().lower()
        if rel not in _VALID_RELATION_SET:
            return
        if contains_credential_like_material(f"{raw_src} {raw_dst}"):
            return
        src = normalize_entity_name(raw_src)
        dst = normalize_entity_name(raw_dst)
        if not src or not dst or src == dst:
            return
        triple = (src, rel, dst)
        if triple not in seen:
            seen.add(triple)
            results.append(triple)

    if triples:
        for item in triples:
            if len(item) == 3:
                _emit(item[0], item[1], item[2])

    if contains_credential_like_material(source_text):
        return results

    safe_words = [
        word for word in source_text.split()
        if not is_credential_like_token(word.strip(",.;:()[]{}\"'"))
    ]
    safe_text = " ".join(safe_words)
    if not safe_text:
        return results

    patterns = _relation_patterns() if safe_text.isascii() else _unicode_relation_patterns()
    for match in patterns.switch_from_to.finditer(safe_text):
        _emit(match.group("src"), "uses", match.group("new"))
        _emit(match.group("old"), "replaced_with", match.group("new"))

    for match in patterns.replace_with.finditer(safe_text):
        _emit(match.group("old"), "replaced_with", match.group("new"))

    for match in patterns.owner_active.finditer(safe_text):
        _emit(match.group("src"), "owned_by", match.group("owner"))

    for relation, pattern in patterns.direct:
        for match in pattern.finditer(safe_text):
            _emit(match.group("src"), relation, match.group("dst"))

    for match in _KV_CONFIG_RE.finditer(safe_text):
        raw_src = match.group("src")
        raw_dst = match.group("dst")
        if is_credential_like_token(f"{raw_src}={raw_dst}"):
            continue
        _emit(raw_src, "configured_as", raw_dst)

    if not results:
        subject_norm = normalize_entity_name(subject)
        for match in patterns.decided_bare.finditer(safe_text):
            anchor = subject_norm or "project-decision"
            _emit(anchor, "decided", match.group("dst"))

    return results


def _guard_file_not_link(path: Path) -> None:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    if _is_link_stat(info) or not stat.S_ISREG(info.st_mode):
        raise _store_refusal(path, "a graph file that is a link or not a regular file")


def _ensure_non_memory_private_dir(directory: Path) -> None:
    """Create ``directory`` safely while lstat-checking its parent and target before mkdir/chmod."""
    parent = directory.parent
    try:
        parent_info = os.lstat(parent)
    except FileNotFoundError:
        _ensure_non_memory_private_dir(parent)
        parent_info = os.lstat(parent)
    if _is_link_stat(parent_info):
        raise _store_refusal(parent, "a symlinked or junctioned parent directory")
    if not stat.S_ISDIR(parent_info.st_mode):
        raise _store_refusal(parent, "a non-directory parent on the graph path", errno.ENOTDIR)

    try:
        info = os.lstat(directory)
    except FileNotFoundError:
        try:
            os.mkdir(directory, 0o700)
        except FileExistsError:
            pass
        info = os.lstat(directory)
    if _is_link_stat(info):
        raise _store_refusal(directory, "a symlinked or junctioned directory")
    if not stat.S_ISDIR(info.st_mode):
        raise _store_refusal(directory, "a non-directory on the graph path", errno.ENOTDIR)
    nofollow, directory_flag = getattr(os, "O_NOFOLLOW", 0), getattr(os, "O_DIRECTORY", 0)
    if nofollow and directory_flag and hasattr(os, "fchmod"):
        fd = os.open(directory, os.O_RDONLY | nofollow | directory_flag)
        try:
            os.fchmod(fd, 0o700)
        finally:
            os.close(fd)
    else:
        try:
            directory.chmod(0o700)
        except OSError:
            pass


def _guard_graph_paths(memory_dir: Path, *, create_dir: bool) -> Path:
    """Validate ``memory_dir`` and ``graph.sqlite`` + ``-wal``/``-shm``/``-journal`` against symlinks."""
    directory = Path(os.path.abspath(Path(memory_dir).expanduser()))
    try:
        dir_info = os.lstat(directory)
    except FileNotFoundError:
        if not create_dir:
            return directory / GRAPH_DB_FILENAME
        if directory.name == "memory":
            ensure_private_dir(directory)
        else:
            _ensure_non_memory_private_dir(directory)
        dir_info = os.lstat(directory)
    if _is_link_stat(dir_info):
        raise _store_refusal(directory, "a symlinked or junctioned memory directory")
    if not stat.S_ISDIR(dir_info.st_mode):
        raise _store_refusal(directory, "a non-directory memory root", errno.ENOTDIR)
    if create_dir and directory.name == "memory":
        ensure_private_dir(directory)

    db_path = directory / GRAPH_DB_FILENAME
    for suffix in _GRAPH_SIDECAR_SUFFIXES:
        _guard_file_not_link(Path(f"{db_path}{suffix}"))
    return db_path


def _chmod_graph_files(db_path: Path) -> None:
    for suffix in _GRAPH_SIDECAR_SUFFIXES:
        candidate = Path(f"{db_path}{suffix}")
        try:
            info = os.lstat(candidate)
        except FileNotFoundError:
            continue
        if _is_link_stat(info) or not stat.S_ISREG(info.st_mode):
            continue
        try:
            os.chmod(candidate, 0o600)
        except OSError:
            pass


def _init_schema(conn: sqlite3.Connection) -> None:
    conn.execute(f"PRAGMA busy_timeout={GRAPH_BUSY_TIMEOUT_MS};")
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS entities (
            entity_id TEXT PRIMARY KEY,
            canonical_name TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            scope_key TEXT NOT NULL,
            first_seen TEXT NOT NULL,
            last_seen TEXT NOT NULL
        );
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS edges (
            edge_id TEXT PRIMARY KEY,
            src_entity TEXT NOT NULL,
            relation TEXT NOT NULL,
            dst_entity TEXT NOT NULL,
            record_id TEXT NOT NULL,
            scope_key TEXT NOT NULL,
            valid_from TEXT NOT NULL,
            valid_to TEXT,
            recorded_at TEXT NOT NULL,
            superseded_by TEXT
        );
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_entities_scope_name ON entities(scope_key, canonical_name);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_edges_scope_src_rel ON edges(scope_key, src_entity, relation);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_edges_scope_dst ON edges(scope_key, dst_entity);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_edges_scope_record ON edges(scope_key, record_id);")
    conn.commit()


def _unlink_corrupt_graph_files(db_path: Path) -> None:
    for suffix in _GRAPH_SIDECAR_SUFFIXES:
        candidate = Path(f"{db_path}{suffix}")
        _guard_file_not_link(candidate)
        try:
            candidate.unlink()
        except FileNotFoundError:
            continue


def _open_writable_graph(memory_dir: Path) -> tuple[sqlite3.Connection, Path]:
    db_path = _guard_graph_paths(memory_dir, create_dir=True)
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(str(db_path), timeout=GRAPH_BUSY_TIMEOUT_MS / 1000.0)
        _init_schema(conn)
    except sqlite3.OperationalError:
        if conn is not None:
            conn.close()
        # NEVER unlink active DB on OperationalError (locked, busy, permission, disk full).
        raise
    except sqlite3.DatabaseError:
        if conn is not None:
            conn.close()
        # Self-heal true file corruption (not OperationalError).
        _unlink_corrupt_graph_files(db_path)
        conn = sqlite3.connect(str(db_path), timeout=GRAPH_BUSY_TIMEOUT_MS / 1000.0)
        _init_schema(conn)
    _chmod_graph_files(db_path)
    return conn, db_path


def _open_readonly_graph(memory_dir: Path, *, no_disk_writes: bool = True) -> sqlite3.Connection | None:
    db_path = _guard_graph_paths(memory_dir, create_dir=False)
    if not db_path.exists():
        return None
    wal_exists = Path(f"{db_path}-wal").exists()
    journal_exists = Path(f"{db_path}-journal").exists()
    timeout_s = GRAPH_BUSY_TIMEOUT_MS / 1000.0
    if no_disk_writes:
        # Never drop immutable=True when a warm WAL or rollback journal is present:
        # opening a WAL store with mode=ro without immutable=1 would create -shm on disk.
        if wal_exists or journal_exists:
            return None
        return connect_readonly(db_path, timeout=timeout_s, immutable=True)

    conn = connect_readonly(db_path, timeout=timeout_s, immutable=False)
    try:
        conn.execute(f"PRAGMA busy_timeout={GRAPH_BUSY_TIMEOUT_MS};")
    except sqlite3.Error:
        conn.close()
        raise
    return conn


def _upsert_entity_row(
    conn: sqlite3.Connection,
    *,
    scope_key: str,
    canonical_name: str,
    entity_type: str,
    seen_at: str,
) -> str:
    ent_id = _entity_id(scope_key, canonical_name)
    row = conn.execute(
        "SELECT first_seen, last_seen FROM entities WHERE entity_id = ?",
        (ent_id,),
    ).fetchone()
    if row is None:
        conn.execute(
            """
            INSERT INTO entities(entity_id, canonical_name, entity_type, scope_key, first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (ent_id, canonical_name, entity_type, scope_key, seen_at, seen_at),
        )
    else:
        first_seen = min(str(row[0]), seen_at)
        last_seen = max(str(row[1]), seen_at)
        if (first_seen, last_seen) == (row[0], row[1]):
            return ent_id
        conn.execute(
            "UPDATE entities SET first_seen = ?, last_seen = ? WHERE entity_id = ?",
            (first_seen, last_seen, ent_id),
        )
    return ent_id


# Only a rebuild starts with empty target scopes and processes
# nondecreasing timestamps. Each relation then has one current destination,
# possibly supported by many independent records.
_OpenEdges = dict[tuple[str, str, str], tuple[str, list[str]]]


def _upsert_bitemporal_edge(
    conn: sqlite3.Connection,
    *,
    scope_key: str,
    src_name: str,
    relation: str,
    dst_name: str,
    record_id: str,
    valid_from: str,
    recorded_at: str,
    src_type: str = "entity",
    dst_type: str = "entity",
    rebuilding: _OpenEdges | None = None,
) -> str | None:
    if contains_credential_like_material(f"{src_name} {dst_name}"):
        return None
    norm_src = normalize_entity_name(src_name)
    norm_dst = normalize_entity_name(dst_name)
    rel = str(relation or "").strip().lower()
    if not scope_key or not norm_src or not norm_dst or norm_src == norm_dst or rel not in _VALID_RELATION_SET:
        return None

    src_id = _upsert_entity_row(
        conn, scope_key=scope_key, canonical_name=norm_src, entity_type=src_type, seen_at=valid_from
    )
    dst_id = _upsert_entity_row(
        conn, scope_key=scope_key, canonical_name=norm_dst, entity_type=dst_type, seen_at=valid_from
    )
    new_edge_id = _edge_id(scope_key, src_id, rel, dst_id, record_id, valid_from)

    existing_same = conn.execute(
        "SELECT edge_id FROM edges WHERE edge_id = ?",
        (new_edge_id,),
    ).fetchone()
    if existing_same is not None:
        return new_edge_id

    if rebuilding is None:
        new_valid_to, new_superseded_by = _fit_edge_interval(
            conn, scope_key, src_id, rel, dst_id, valid_from, new_edge_id,
        )
    else:
        # No successor can exist in an ordered rebuild. Repeated evidence
        # extends the open group without reading it. A destination change
        # closes each prior edge exactly once, including equal-time ties.
        key = (scope_key, src_id, rel)
        current = rebuilding.get(key)
        if current is None or current[0] != dst_id:
            if current is not None:
                conn.executemany(
                    "UPDATE edges SET valid_to = ?, superseded_by = ? WHERE edge_id = ?",
                    ((valid_from, new_edge_id, prior) for prior in current[1]),
                )
            current = rebuilding[key] = (dst_id, [])
        current[1].append(new_edge_id)
        new_valid_to = new_superseded_by = None

    conn.execute(
        """
        INSERT INTO edges(
            edge_id, src_entity, relation, dst_entity, record_id,
            scope_key, valid_from, valid_to, recorded_at, superseded_by
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            new_edge_id,
            src_id,
            rel,
            dst_id,
            record_id,
            scope_key,
            valid_from,
            new_valid_to,
            recorded_at,
            new_superseded_by,
        ),
    )
    return new_edge_id


def _fit_edge_interval(
    conn: sqlite3.Connection, scope_key: str, src_id: str, rel: str,
    dst_id: str, valid_from: str, new_edge_id: str,
) -> tuple[str | None, str | None]:
    """Incremental writes may arrive out of order and must inspect both sides."""
    # 1. Shorten any conflicting predecessor edge whose validity interval covers `valid_from`
    #    (both open-ended active edges and previously closed [T1, T3) intervals when inserting T2).
    covering_rows = conn.execute(
        """
        SELECT edge_id, dst_entity
        FROM edges
        WHERE scope_key = ?
          AND src_entity = ?
          AND relation = ?
          AND valid_from <= ?
          AND (valid_to IS NULL OR valid_to > ?)
        ORDER BY valid_from ASC, edge_id ASC
        """,
        (scope_key, src_id, rel, valid_from, valid_from),
    ).fetchall()

    for prior_edge_id, prior_dst_id in covering_rows:
        if str(prior_dst_id) == dst_id:
            continue
        conn.execute(
            "UPDATE edges SET valid_to = ?, superseded_by = ? WHERE edge_id = ?",
            (valid_from, new_edge_id, str(prior_edge_id)),
        )

    # 2. Cap the new edge at the earliest conflicting successor edge (for out-of-order historical inserts).
    successor = conn.execute(
        """
        SELECT edge_id, valid_from
        FROM edges
        WHERE scope_key = ?
          AND src_entity = ?
          AND relation = ?
          AND dst_entity != ?
          AND valid_from > ?
        ORDER BY valid_from ASC, edge_id ASC
        LIMIT 1
        """,
        (scope_key, src_id, rel, dst_id, valid_from),
    ).fetchone()

    new_valid_to = str(successor[1]) if successor is not None else None
    new_superseded_by = str(successor[0]) if successor is not None else None
    return new_valid_to, new_superseded_by


def upsert_entity_edge(
    memory_dir: Path | str,
    *,
    scope_key: str,
    src_entity: str,
    relation: str,
    dst_entity: str,
    record_id: str,
    valid_from: str | datetime | None = None,
    recorded_at: str | datetime | None = None,
) -> str | None:
    """Insert one bitemporal edge into ``<memory_dir>/graph.sqlite`` with invalidation."""
    vf = normalize_timestamp(valid_from)
    rec_at = normalize_timestamp(recorded_at, default=vf)
    conn, db_path = _open_writable_graph(Path(memory_dir))
    try:
        edge_id = _upsert_bitemporal_edge(
            conn,
            scope_key=scope_key,
            src_name=src_entity,
            relation=relation,
            dst_name=dst_entity,
            record_id=record_id,
            valid_from=vf,
            recorded_at=rec_at,
        )
        conn.commit()
    finally:
        conn.close()
    _chmod_graph_files(db_path)
    return edge_id


def _record_valid_from(record: Mapping[str, Any]) -> str | None:
    """Canonical UTC timestamp for a record, or ``None`` when missing/malformed."""
    admission = record.get("admission") if isinstance(record.get("admission"), Mapping) else {}
    for raw in (
        record.get("approved_at"),
        admission.get("admitted_at"),
        record.get("created_at"),
        record.get("updated_at"),
    ):
        parsed = parse_timestamp(str(raw or ""))
        if parsed is not None:
            return parsed
    return None


def _record_entities_and_triples(
    record: Mapping[str, Any],
    *,
    extra_triples: Sequence[tuple[str, str, str]] | None = None,
) -> tuple[list[tuple[str, str]], list[tuple[str, str, str]]]:
    summary = str(record.get("summary", "") or "")
    subject = str(record.get("subject", "") or "")
    raw_tags = record.get("tags")
    tags = [str(item) for item in raw_tags] if isinstance(raw_tags, list) else []
    entities = extract_entities_from_text(summary, tags=tags, subject=subject)
    triples = extract_relations_from_text(summary, subject=subject, triples=extra_triples)
    return entities, triples


def is_graph_eligible_record(record: Mapping[str, Any]) -> bool:
    """Return True when ``record`` may be indexed into the shared ``graph.sqlite`` store.

    Enforces:
    - approved admission state (``approved_auto_safe`` or ``approved_manual``)
    - valid non-empty ``record_id``, ``scope_key``, and canonical timestamp
    - not superseded and not in the ``archive`` attention tier
    - strict principal isolation: ``principal_recall_decision(record, None, shared_surface=False)``
      must allow the record (v3 principal-bound records never enter shared ``graph.sqlite``)
    - full-text credential exclusion on ``summary``
    """
    if not isinstance(record, Mapping):
        return False
    record_id = str(record.get("record_id", "") or "").strip()
    if not record_id or not scope_key_for_record(record):
        return False
    if _record_valid_from(record) is None:
        return False
    admission = record.get("admission")
    state = str(admission.get("state", "") or "") if isinstance(admission, Mapping) else ""
    if state not in {"approved_auto_safe", "approved_manual"}:
        return False
    if str(record.get("superseded_by", "") or "").strip():
        return False
    attention = record.get("attention")
    tier = str(attention.get("tier", "") or "").strip().lower() if isinstance(attention, Mapping) else ""
    if tier == "archive":
        return False
    if not bool(principal_recall_decision(dict(record), None, shared_surface=False).get("allowed")):
        return False
    if contains_credential_like_material(str(record.get("summary", "") or "")):
        return False
    return True


def index_record_into_graph(
    memory_dir: Path | str,
    record: Mapping[str, Any],
    *,
    triples: Sequence[tuple[str, str, str]] | None = None,
    recorded_at: str | datetime | None = None,
) -> dict[str, Any]:
    """Incrementally index one approved, eligible, non-principal-restricted record into ``graph.sqlite``."""
    if not is_graph_eligible_record(record):
        return {"ingested": False, "entity_count": 0, "edge_count": 0}
    return ingest_record_to_graph(
        memory_dir,
        record,
        triples=triples,
        recorded_at=recorded_at,
    )


def ingest_record_to_graph(
    memory_dir: Path | str,
    record: Mapping[str, Any],
    *,
    triples: Sequence[tuple[str, str, str]] | None = None,
    recorded_at: str | datetime | None = None,
) -> dict[str, Any]:
    """Extract entities and bitemporal edges from one record and upsert into ``graph.sqlite``."""
    scope_key = scope_key_for_record(record)
    record_id = str(record.get("record_id", "") or "").strip()
    valid_from = _record_valid_from(record)
    if not scope_key or not record_id or valid_from is None:
        return {"ingested": False, "entity_count": 0, "edge_count": 0}
    rec_at = normalize_timestamp(recorded_at)
    entities, extracted_triples = _record_entities_and_triples(record, extra_triples=triples)
    entity_types = dict(entities)

    conn, db_path = _open_writable_graph(Path(memory_dir))
    edge_ids: list[str] = []
    try:
        for name, ent_type in entities:
            _upsert_entity_row(
                conn,
                scope_key=scope_key,
                canonical_name=name,
                entity_type=ent_type,
                seen_at=valid_from,
            )
        for src_name, rel, dst_name in extracted_triples:
            edge_id = _upsert_bitemporal_edge(
                conn,
                scope_key=scope_key,
                src_name=src_name,
                relation=rel,
                dst_name=dst_name,
                record_id=record_id,
                valid_from=valid_from,
                recorded_at=rec_at,
                src_type=entity_types.get(src_name, "entity"),
                dst_type=entity_types.get(dst_name, "entity"),
            )
            if edge_id:
                edge_ids.append(edge_id)
        conn.commit()
    finally:
        conn.close()
    _chmod_graph_files(db_path)
    return {
        "ingested": True,
        "record_id": record_id,
        "scope_key": scope_key,
        "entity_count": len(entities),
        "edge_count": len(edge_ids),
        "edge_ids": edge_ids,
    }


def sync_records_to_graph(
    memory_dir: Path | str,
    records: Iterable[Mapping[str, Any]],
    *,
    rebuild: bool = False,
    scope_keys: Sequence[str] | None = None,
    record_triples: Mapping[str, Sequence[tuple[str, str, str]]] | None = None,
    recorded_at: str | datetime | None = None,
) -> dict[str, Any]:
    """Sync a batch of records chronologically into ``<memory_dir>/graph.sqlite``.

    When ``scope_keys`` is provided with ``rebuild=True``, only entities and edges
    belonging to those ``scope_keys`` are deleted and rebuilt; other scopes in the
    shared ``graph.sqlite`` are preserved untouched.
    """
    normalized_scopes: tuple[str, ...] | None = None
    if scope_keys is not None:
        normalized_scopes = tuple(dict.fromkeys(str(s).strip() for s in scope_keys if str(s or "").strip()))

    prepared: list[tuple[str, str, str, Mapping[str, Any]]] = []
    for rec in records:
        scope_key = scope_key_for_record(rec)
        record_id = str(rec.get("record_id", "") or "").strip()
        valid_from = _record_valid_from(rec)
        if not scope_key or not record_id or valid_from is None:
            continue
        if normalized_scopes is not None and scope_key not in normalized_scopes:
            continue
        prepared.append((valid_from, record_id, scope_key, rec))
    prepared.sort(key=lambda item: (item[0], item[1]))

    rec_at = normalize_timestamp(recorded_at)
    conn, db_path = _open_writable_graph(Path(memory_dir))
    try:
        if rebuild:
            if normalized_scopes is None:
                conn.execute("DELETE FROM edges;")
                conn.execute("DELETE FROM entities;")
            elif normalized_scopes:
                placeholders = ",".join("?" for _ in normalized_scopes)
                conn.execute(f"DELETE FROM edges WHERE scope_key IN ({placeholders});", normalized_scopes)
                conn.execute(f"DELETE FROM entities WHERE scope_key IN ({placeholders});", normalized_scopes)

        rebuilding: _OpenEdges | None = {} if rebuild else None
        for valid_from, record_id, scope_key, record in prepared:
            extra = record_triples.get(record_id) if record_triples else None
            entities, triples = _record_entities_and_triples(record, extra_triples=extra)
            entity_types = dict(entities)
            for name, ent_type in entities:
                _upsert_entity_row(
                    conn,
                    scope_key=scope_key,
                    canonical_name=name,
                    entity_type=ent_type,
                    seen_at=valid_from,
                )
            for src_name, rel, dst_name in triples:
                _upsert_bitemporal_edge(
                    conn,
                    scope_key=scope_key,
                    src_name=src_name,
                    relation=rel,
                    dst_name=dst_name,
                    record_id=record_id,
                    valid_from=valid_from,
                    recorded_at=rec_at,
                    src_type=entity_types.get(src_name, "entity"),
                    dst_type=entity_types.get(dst_name, "entity"),
                    rebuilding=rebuilding,
                )
        conn.commit()
        if normalized_scopes is not None:
            if normalized_scopes:
                placeholders = ",".join("?" for _ in normalized_scopes)
                entity_count = int(
                    conn.execute(f"SELECT COUNT(*) FROM entities WHERE scope_key IN ({placeholders});", normalized_scopes).fetchone()[0]
                )
                edge_count = int(
                    conn.execute(f"SELECT COUNT(*) FROM edges WHERE scope_key IN ({placeholders});", normalized_scopes).fetchone()[0]
                )
                active_edge_count = int(
                    conn.execute(
                        f"SELECT COUNT(*) FROM edges WHERE scope_key IN ({placeholders}) AND valid_to IS NULL;",
                        normalized_scopes,
                    ).fetchone()[0]
                )
            else:
                entity_count = edge_count = active_edge_count = 0
        else:
            entity_count = int(conn.execute("SELECT COUNT(*) FROM entities;").fetchone()[0])
            edge_count = int(conn.execute("SELECT COUNT(*) FROM edges;").fetchone()[0])
            active_edge_count = int(conn.execute("SELECT COUNT(*) FROM edges WHERE valid_to IS NULL;").fetchone()[0])
        superseded_edge_count = edge_count - active_edge_count
    finally:
        conn.close()
    _chmod_graph_files(db_path)
    return {
        "schema_version": GRAPH_SCHEMA_VERSION,
        "db_path": str(db_path),
        "scope_keys": list(normalized_scopes) if normalized_scopes is not None else None,
        "records_synced": len(prepared),
        "entity_count": entity_count,
        "edge_count": edge_count,
        "active_edge_count": active_edge_count,
        "superseded_edge_count": superseded_edge_count,
    }


def build_in_memory_graph_snapshot(
    records: Iterable[Mapping[str, Any]],
    *,
    record_triples: Mapping[str, Sequence[tuple[str, str, str]]] | None = None,
) -> dict[str, Any]:
    """Build the same bitemporal entity graph strictly in memory (zero disk writes).

    Used by dry-run reflection so dry runs observe identical entity counts,
    active state tables, and contradiction transitions without touching disk.
    """
    prepared: list[tuple[str, str, str, Mapping[str, Any]]] = []
    for rec in records:
        scope_key = scope_key_for_record(rec)
        record_id = str(rec.get("record_id", "") or "").strip()
        valid_from = _record_valid_from(rec)
        if not scope_key or not record_id or valid_from is None:
            continue
        prepared.append((valid_from, record_id, scope_key, rec))
    prepared.sort(key=lambda item: (item[0], item[1]))

    conn = sqlite3.connect(":memory:")
    try:
        conn.execute(
            """
            CREATE TABLE entities (
                entity_id TEXT PRIMARY KEY,
                canonical_name TEXT NOT NULL,
                entity_type TEXT NOT NULL,
                scope_key TEXT NOT NULL,
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL
            );
            """
        )
        conn.execute(
            """
            CREATE TABLE edges (
                edge_id TEXT PRIMARY KEY,
                src_entity TEXT NOT NULL,
                relation TEXT NOT NULL,
                dst_entity TEXT NOT NULL,
                record_id TEXT NOT NULL,
                scope_key TEXT NOT NULL,
                valid_from TEXT NOT NULL,
                valid_to TEXT,
                recorded_at TEXT NOT NULL,
                superseded_by TEXT
            );
            """
        )
        rec_at = _now_timestamp()
        for valid_from, record_id, scope_key, record in prepared:
            extra = record_triples.get(record_id) if record_triples else None
            entities, triples = _record_entities_and_triples(record, extra_triples=extra)
            entity_types = dict(entities)
            for name, ent_type in entities:
                _upsert_entity_row(
                    conn,
                    scope_key=scope_key,
                    canonical_name=name,
                    entity_type=ent_type,
                    seen_at=valid_from,
                )
            for src_name, rel, dst_name in triples:
                _upsert_bitemporal_edge(
                    conn,
                    scope_key=scope_key,
                    src_name=src_name,
                    relation=rel,
                    dst_name=dst_name,
                    record_id=record_id,
                    valid_from=valid_from,
                    recorded_at=rec_at,
                    src_type=entity_types.get(src_name, "entity"),
                    dst_type=entity_types.get(dst_name, "entity"),
                )

        entity_rows = conn.execute(
            "SELECT entity_id, canonical_name, entity_type, scope_key, first_seen, last_seen FROM entities ORDER BY scope_key, canonical_name"
        ).fetchall()
        entity_names = {str(row[0]): str(row[1]) for row in entity_rows}
        edge_rows = conn.execute(
            """
            SELECT edge_id, src_entity, relation, dst_entity, record_id, scope_key, valid_from, valid_to, recorded_at, superseded_by
            FROM edges
            ORDER BY scope_key, valid_from, edge_id
            """
        ).fetchall()
    finally:
        conn.close()

    entities_out = [
        {
            "entity_id": str(row[0]),
            "canonical_name": str(row[1]),
            "entity_type": str(row[2]),
            "scope_key": str(row[3]),
            "first_seen": str(row[4]),
            "last_seen": str(row[5]),
        }
        for row in entity_rows
    ]
    edges_out = [
        {
            "edge_id": str(row[0]),
            "src_entity": str(row[1]),
            "src_name": entity_names.get(str(row[1]), str(row[1])),
            "relation": str(row[2]),
            "dst_entity": str(row[3]),
            "dst_name": entity_names.get(str(row[3]), str(row[3])),
            "record_id": str(row[4]),
            "scope_key": str(row[5]),
            "valid_from": str(row[6]),
            "valid_to": str(row[7]) if row[7] is not None else None,
            "recorded_at": str(row[8]),
            "superseded_by": str(row[9]) if row[9] is not None else None,
        }
        for row in edge_rows
    ]
    active_edges = [edge for edge in edges_out if edge["valid_to"] is None]
    return {
        "schema_version": GRAPH_SCHEMA_VERSION,
        "records_synced": len(prepared),
        "entity_count": len(entities_out),
        "edge_count": len(edges_out),
        "active_edge_count": len(active_edges),
        "superseded_edge_count": len(edges_out) - len(active_edges),
        "entities": entities_out,
        "edges": edges_out,
        "active_edges": active_edges,
    }


def _normalize_query_terms(query_terms: Iterable[str] | str) -> tuple[str, ...]:
    terms: list[str] = []
    seen: set[str] = set()

    def _add_term(raw: str) -> None:
        norm = normalize_entity_name(raw)
        if norm and norm not in seen:
            seen.add(norm)
            terms.append(norm)

    if isinstance(query_terms, str):
        if contains_credential_like_material(query_terms):
            return ()
        for name, _etype in extract_entities_from_text(query_terms):
            _add_term(name)
        for piece in re.findall(r"[A-Za-z0-9가-힣\u4e00-\u9fff][A-Za-z0-9가-힣\u4e00-\u9fff_.:/\-]{1,79}", query_terms):
            _add_term(piece)
    else:
        for raw in query_terms:
            text = str(raw or "")
            if contains_credential_like_material(text):
                continue
            _add_term(text)
            for piece in re.findall(r"[A-Za-z0-9가-힣\u4e00-\u9fff][A-Za-z0-9가-힣\u4e00-\u9fff_.:/\-]{1,79}", text):
                _add_term(piece)
    return tuple(terms)


def _entity_matches_terms(canonical_name: str, terms: tuple[str, ...]) -> bool:
    if canonical_name in terms:
        return True
    parts = set(re.split(r"[-_./:]", canonical_name))
    for term in terms:
        if len(term) >= 3 and term in parts:
            return True
    return False


def _empty_neighbor_result(scope_keys: tuple[str, ...], as_of_iso: str | None) -> dict[str, Any]:
    return {
        "schema_version": GRAPH_SCHEMA_VERSION,
        "scope_keys": list(scope_keys),
        "as_of": as_of_iso,
        "matched_entities": [],
        "neighbor_entities": [],
        "edges": [],
        "record_ids": [],
        "direct_record_ids": [],
        "expanded_record_ids": [],
    }


def query_entity_neighbors(
    memory_dir: Path | str,
    query_terms: Iterable[str] | str,
    scope_keys: Iterable[str],
    *,
    as_of: str | datetime | None = None,
    active_only: bool = True,
    no_disk_writes: bool = True,
    max_records: int = 24,
) -> dict[str, Any]:
    """Perform scope-isolated 1-hop entity graph expansion with optional bitemporal ``as_of``.

    Raises ``ValueError`` when ``as_of`` is supplied but malformed, and ``OSError``
    when the graph directory or any SQLite sidecar is a symlink.
    """
    normalized_scopes = tuple(dict.fromkeys(str(s).strip() for s in scope_keys if str(s or "").strip()))
    as_of_iso: str | None = None
    if as_of is not None:
        as_of_iso = parse_timestamp(as_of)
        if as_of_iso is None:
            raise ValueError(f"invalid as_of timestamp: {as_of!r}")

    if not normalized_scopes:
        return _empty_neighbor_result((), as_of_iso)

    conn: sqlite3.Connection | None = None
    try:
        conn = _open_readonly_graph(Path(memory_dir), no_disk_writes=no_disk_writes)
        if conn is None:
            return _empty_neighbor_result(normalized_scopes, as_of_iso)

        terms = _normalize_query_terms(query_terms)
        if not terms:
            return _empty_neighbor_result(normalized_scopes, as_of_iso)

        scope_placeholders = ",".join("?" for _ in normalized_scopes)
        entity_rows = conn.execute(
            f"""
            SELECT entity_id, canonical_name, entity_type, scope_key, first_seen, last_seen
            FROM entities
            WHERE scope_key IN ({scope_placeholders})
            ORDER BY scope_key ASC, canonical_name ASC
            """,
            normalized_scopes,
        ).fetchall()

        entities_by_id: dict[str, dict[str, str]] = {}
        seed_ids: list[str] = []
        for row in entity_rows:
            ent = {
                "entity_id": str(row[0]),
                "canonical_name": str(row[1]),
                "entity_type": str(row[2]),
                "scope_key": str(row[3]),
                "first_seen": str(row[4]),
                "last_seen": str(row[5]),
            }
            entities_by_id[ent["entity_id"]] = ent
            if _entity_matches_terms(ent["canonical_name"], terms):
                seed_ids.append(ent["entity_id"])

        if not seed_ids:
            return _empty_neighbor_result(normalized_scopes, as_of_iso)

        if as_of_iso is not None:
            temporal_clause = "valid_from <= ? AND (valid_to IS NULL OR valid_to > ?)"
            temporal_params: tuple[str, ...] = (as_of_iso, as_of_iso)
        elif active_only:
            temporal_clause = "valid_to IS NULL"
            temporal_params = ()
        else:
            temporal_clause = "1 = 1"
            temporal_params = ()

        edge_rows = conn.execute(
            f"""
            SELECT edge_id, src_entity, relation, dst_entity, record_id, scope_key, valid_from, valid_to, recorded_at, superseded_by
            FROM edges
            WHERE scope_key IN ({scope_placeholders}) AND {temporal_clause}
            ORDER BY valid_from DESC, edge_id ASC
            """,
            (*normalized_scopes, *temporal_params),
        ).fetchall()
    except sqlite3.Error:
        return _empty_neighbor_result(normalized_scopes, as_of_iso)
    finally:
        if conn is not None:
            conn.close()

    seed_set = set(seed_ids)
    neighbor_ids: set[str] = set()
    direct_edges: list[dict[str, Any]] = []
    remaining_edges: list[tuple[Any, ...]] = []

    def _format_edge(row: tuple[Any, ...], hop: int) -> dict[str, Any]:
        src_id = str(row[1])
        dst_id = str(row[3])
        return {
            "edge_id": str(row[0]),
            "src_entity": src_id,
            "src_name": entities_by_id.get(src_id, {}).get("canonical_name", src_id),
            "relation": str(row[2]),
            "dst_entity": dst_id,
            "dst_name": entities_by_id.get(dst_id, {}).get("canonical_name", dst_id),
            "record_id": str(row[4]),
            "scope_key": str(row[5]),
            "valid_from": str(row[6]),
            "valid_to": str(row[7]) if row[7] is not None else None,
            "recorded_at": str(row[8]),
            "superseded_by": str(row[9]) if row[9] is not None else None,
            "hop": hop,
        }

    for row in edge_rows:
        src_id = str(row[1])
        dst_id = str(row[3])
        if src_id in seed_set or dst_id in seed_set:
            direct_edges.append(_format_edge(row, hop=0))
            if src_id in seed_set and dst_id not in seed_set:
                neighbor_ids.add(dst_id)
            if dst_id in seed_set and src_id not in seed_set:
                neighbor_ids.add(src_id)
        else:
            remaining_edges.append(row)

    hop1_edges: list[dict[str, Any]] = []
    if neighbor_ids:
        for row in remaining_edges:
            src_id = str(row[1])
            dst_id = str(row[3])
            if src_id in neighbor_ids or dst_id in neighbor_ids:
                hop1_edges.append(_format_edge(row, hop=1))

    direct_record_ids: list[str] = []
    expanded_record_ids: list[str] = []
    seen_records: set[str] = set()
    limit = max(int(max_records), 0)

    for edge in direct_edges:
        rec_id = str(edge["record_id"])
        if rec_id and rec_id not in seen_records:
            seen_records.add(rec_id)
            direct_record_ids.append(rec_id)

    for edge in hop1_edges:
        rec_id = str(edge["record_id"])
        if rec_id and rec_id not in seen_records:
            seen_records.add(rec_id)
            expanded_record_ids.append(rec_id)

    all_record_ids = (direct_record_ids + expanded_record_ids)[:limit]
    return {
        "schema_version": GRAPH_SCHEMA_VERSION,
        "scope_keys": list(normalized_scopes),
        "as_of": as_of_iso,
        "matched_entities": [entities_by_id[eid] for eid in seed_ids if eid in entities_by_id],
        "neighbor_entities": [
            entities_by_id[eid]
            for eid in sorted(neighbor_ids)
            if eid in entities_by_id
        ],
        "edges": direct_edges + hop1_edges,
        "record_ids": all_record_ids,
        "direct_record_ids": direct_record_ids[:limit],
        "expanded_record_ids": expanded_record_ids[: max(limit - len(direct_record_ids), 0)],
    }
