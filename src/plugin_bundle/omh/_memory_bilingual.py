"""Exact Korean/English developer topics for otherwise unanswered recall.

An alias is a contiguous phrase in one live summary. Never infer a
translation from nearby records, combine tags, or index translated words.
"""
from __future__ import annotations

import re
from typing import Any
import unicodedata


# Terms with multiple senses such as "backup" cannot anchor a topic alone.
# Keep this vocabulary reversible, independent of the OS and the chat locale.
_ANCHORS = {
    "authentication": "인증", "branch": "브랜치", "build": "빌드", "cache": "캐시",
    "cluster": "클러스터", "code": "코드", "commit": "커밋", "container": "컨테이너",
    "database": "데이터베이스", "deployment": "배포", "endpoint": "엔드포인트",
    "gateway": "게이트웨이", "index": "인덱스", "login": "로그인", "migration": "마이그레이션",
    "pipeline": "파이프라인", "proxy": "프록시", "repository": "저장소", "rollback": "롤백",
    "schema": "스키마", "server": "서버", "session": "세션", "webhook": "웹훅",
}
_TO_KOREAN = {
    **_ANCHORS, "backup": "백업", "configuration": "설정", "connection": "연결",
    "encryption": "암호화", "error": "오류", "expiration": "만료", "invalidation": "무효화",
    "log": "로그", "policy": "정책", "protection": "보호", "replication": "복제",
    "retention": "보존", "retry": "재시도", "review": "리뷰", "security": "보안",
    "timeout": "타임아웃", "version": "버전",
}
_TO_ENGLISH = {value: key for key, value in _TO_KOREAN.items()}
_PLURALS = {
    "backups": "backup", "branches": "branch", "builds": "build", "clusters": "cluster",
    "commits": "commit", "connections": "connection", "containers": "container", "deployments": "deployment",
    "endpoints": "endpoint", "errors": "error", "logs": "log", "migrations": "migration",
    "policies": "policy", "retries": "retry", "reviews": "review", "servers": "server",
    "sessions": "session", "timeouts": "timeout", "versions": "version",
}
_EN_PREFIX = frozenset("what where when which is are our my the".split())
_KO_SUFFIX = frozenset("언제 언제야 어디 어디야 어디에 얼마야 어떻게 해 있나요 있어 알려줘 알려주세요".split())
_PARTICLE = r"(?:은|는|을|를|이|가|에는|에서|에|으로|로)"
_NEGATION = re.compile(r"\b(?:no|not|never|without|avoid|disabled|[a-z]+n['’]t)\b|않|아니|없|금지|말고|(?:^|\s)(?:안|못)\s")


def _counterpart(query: str) -> re.Pattern[str] | None:
    if len(query) > 160:
        return None
    words = unicodedata.normalize("NFC", query).strip().rstrip("?!.").lower().split()
    english = query.isascii()
    if english:
        while words and words[0] in _EN_PREFIX:
            words.pop(0)
        if words:
            words[-1] = _PLURALS.get(words[-1], words[-1])
    else:
        while words and words[-1] in _KO_SUFFIX:
            words.pop()
        if words and words[-1] not in _TO_ENGLISH:
            words[-1] = re.sub(_PARTICLE + "$", "", words[-1])
        words = [_TO_ENGLISH.get(word, "") for word in words]
    if not 2 <= len(words) <= 4 or len(set(words)) != len(words):
        return None
    if not _ANCHORS.keys() & set(words) or any(word not in _TO_KOREAN for word in words):
        return None
    if english:
        pattern = " ".join(_TO_KOREAN[word] for word in words) + _PARTICLE + "?"
    else:
        endings = [words[-1], *(plural for plural, word in _PLURALS.items() if word == words[-1])]
        pattern = " ".join(words[:-1]) + " (?:" + "|".join(endings) + ")"
    # Only the closed vocabulary reaches this pattern. Avoid identifiers,
    # paths, compound words and filenames in either script.
    return re.compile(r"(?:^|\s)" + pattern + r"(?=$|\s|[,.:;!?](?:\s|$))")


def unique_bilingual_topic(
    query: str, records: list[dict[str, Any]], live: list[bool] | None,
) -> int | None:
    """Return one live matching row, abstaining on ambiguity or a negative."""
    phrase = _counterpart(query)
    if phrase is None:
        return None
    hit = None
    for index, record in enumerate(records):
        if live is not None and not live[index]:
            continue
        summary = unicodedata.normalize("NFC", str(record.get("summary", ""))).lower()
        if phrase.search(summary):
            if hit is not None or _NEGATION.search(summary):
                return None
            hit = index
    return hit
