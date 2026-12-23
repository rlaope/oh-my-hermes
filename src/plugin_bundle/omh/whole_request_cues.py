"""Requests that count only as the entire message, and the one form they are compared in.

"polish this page" asks for a page; "polish this page of my essay" and
"critique this UI library's license" hold the same words and do not. Each
phrase here names its skill only when it is all the person said. The router
(`routing/recommend.py`), the awareness hint and `show_reel_cues` read the
same comparison, so they agree on what counts as the whole message.

Asking politely is still the same request, so `whole_request_key` folds a
closed set of courtesies, word by word: an opener from `request_lead`, a
trailing "please", 좀 and 하나, and the 줘/주세요 endings of the listed
verbs, spaced or not. Any other word stays in the key and matches nothing.
Stdlib only.
"""

from __future__ import annotations

import unicodedata

from .request_lead import after_courtesy
from .text_fold import _drop_combining


WHOLE_REQUEST_PHRASES: dict[str, tuple[str, ...]] = {
    "frontend": (
        "make this page beautiful", "make this page look better", "polish this page", "polish this UI",
        "match this screenshot exactly", "이 페이지 예쁘게 만들어줘", "beautiful website", "premium design",
        "high quality design",
    ),
    "visual-qa": (
        "is this page good", "does this page look good", "review the design of this page", "critique this page",
        "critique this UI", "디자인 평가해줘",
        # Folded in from two retired skills; inside a longer sentence these are
        # ordinary nouns.
        "design award", "award bar score", "publishing quality", "pdf design quality", "ppt design quality",
        "pastikan desain memenuhi standar premium",
    ),
}
_TRAILING_COURTESY = frozenset({"please", "pls", "plz"})
_KOREAN_SOFTENERS = frozenset({"좀", "하나"})
_KOREAN_REQUEST_VERBS = ("만들어", "평가해", "올려", "높여", "개선해", "바꿔")
_KOREAN_POLITE_WORDS = {f"{verb}주세요": f"{verb}줘" for verb in _KOREAN_REQUEST_VERBS}
_KOREAN_SPACED_ENDINGS = {
    (verb, ending): f"{verb}줘" for verb in _KOREAN_REQUEST_VERBS for ending in ("줘", "주세요")
}


def _fold(text: str) -> str:
    # The router passes NFKD text without combining marks and the plugin raw
    # text; recomposing Hangul after the same fold makes the two read alike.
    return unicodedata.normalize("NFKC", _drop_combining(unicodedata.normalize("NFKD", text.casefold())))


def whole_request_key(text: str) -> tuple[str, ...]:
    """The words of `text` with its closed courtesies folded, for equality with another key."""
    words = after_courtesy(_fold(text)).rstrip("?.! ").split()
    if len(words) > 1 and words[-1] in _TRAILING_COURTESY:
        words = [*words[:-2], words[-2].rstrip(",")]
    words = [word for word in words if word not in _KOREAN_SOFTENERS]
    if tuple(words[-2:]) in _KOREAN_SPACED_ENDINGS:
        words = [*words[:-2], _KOREAN_SPACED_ENDINGS[tuple(words[-2:])]]
    elif words:
        words = [*words[:-1], _KOREAN_POLITE_WORDS.get(words[-1], words[-1])]
    return tuple(words)


_SKILL_BY_KEY = {
    whole_request_key(phrase): skill for skill, phrases in WHOLE_REQUEST_PHRASES.items() for phrase in phrases
}


def whole_request_skill(message: str) -> str:
    """The skill whose phrase the entire message is, or ""."""
    return _SKILL_BY_KEY.get(whole_request_key(message), "")
