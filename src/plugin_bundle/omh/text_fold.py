"""How routing folds and splits text: one implementation for the router and the plugin bundle.

The router's `localization` and the workflow-intent classifier
(`workflow_intent`) read a message through these functions, and the bundle's
route hint runs that same classifier. Hermes loads the bundle with its own
interpreter, which often cannot import the `omh` package, so the functions live
here and `omh.routing.localization` / `omh.routing.visual_qa_cues` import them
rather than the other way round. Stdlib only.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import lru_cache, wraps
from threading import local
import re
import unicodedata

TOKEN_RE = re.compile(r"[^\W_][^\W_'-]*(?:-[^\W_][^\W_'-]*)?", re.UNICODE)
ROUTING_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "are",
        "as",
        "for",
        "in",
        "is",
        "of",
        "or",
        "to",
        "with",
        "that",
        "this",
        "when",
        "use",
        "user",
        "task",
        "request",
        "workflow",
        "skill",
        "agent",
        "hermes",
    }
)


# A count-only LRU can pin thousands of pasted logs, their folded forms,
# token sets and rankings. Only short text gets a process lifetime.
_PROCESS_TEXT_LIMIT = 2048
_request = local()


@contextmanager
def routing_text_scope() -> Iterator[None]:
    """Share expensive reads only within one synchronous hook or routing call.

    A thread-local keeps results out of copied contexts and worker tasks.
    Nested readers share the outer scope, which drops all entries on return
    or error. No code inside this scope may suspend across an await.
    """
    if hasattr(_request, "caches"):
        yield
        return
    _request.caches = {}
    try:
        yield
    finally:
        for cache in _request.caches.values():
            cache.cache_clear()
        del _request.caches


def message_cache(*, maxsize: int, request_maxsize: int = 16, text_size: Callable[..., int] | None = None):
    """An LRU for a message-first function, with request-only reuse of long text.

    Composite keys supply their text size, including any original hidden by
    masking. A zero maxsize keeps even short reads request-local. cache_info
    and cache_parameters describe the process LRU only.
    """
    request_limit = min(maxsize, request_maxsize) if maxsize else request_maxsize

    def decorate(function):
        persistent = lru_cache(maxsize=maxsize)(function)
        first_parameter = function.__code__.co_varnames[0]

        @wraps(function)
        def read(*args, **kwargs):
            if text_size is None:
                size = len(args[0] if args else kwargs[first_parameter])
            else:
                size = text_size(*args, **kwargs)
            if maxsize and size <= _PROCESS_TEXT_LIMIT:
                return persistent(*args, **kwargs) if kwargs else persistent(*args)
            caches = getattr(_request, "caches", None)
            if caches is None:
                return function(*args, **kwargs)
            cache = caches.get(function)
            if cache is None:
                cache = caches[function] = lru_cache(maxsize=request_limit)(function)
            return cache(*args, **kwargs)

        def clear():
            persistent.cache_clear()
            cache = getattr(_request, "caches", {}).get(function)
            if cache is not None:
                cache.cache_clear()

        read.cache_info = persistent.cache_info
        read.cache_parameters = persistent.cache_parameters
        read.cache_clear = clear
        return read

    return decorate


@message_cache(maxsize=8192)
def fold_for_match(value: str) -> str:
    """NFKC, case-folded, with combining marks dropped: the fold every routing matcher compares in."""
    if type(value) is str and value.isascii():
        return value.casefold()
    normalized = unicodedata.normalize("NFKC", value).casefold()
    if type(normalized) is str and normalized.isascii():
        return normalized
    decomposed = unicodedata.normalize("NFKD", normalized)
    combining = unicodedata.combining
    return "".join([char for char in decomposed if not combining(char)])


def normalized_phrase(value: str) -> str:
    return fold_for_match(value)


def routing_terms(value: str) -> set[str]:
    return set(_routing_terms_cached(value))


@message_cache(maxsize=8192)
def _routing_terms_cached(value: str) -> frozenset[str]:
    folded = fold_for_match(value)
    terms: set[str] = set()
    for raw_token in TOKEN_RE.findall(folded):
        token = raw_token.strip("-")
        if token:
            terms.add(token)
            terms.update(part for part in token.split("-") if part)
    return frozenset(terms)


def routing_tokens(value: str, *, stopwords: set[str] | frozenset[str] | None = None) -> set[str]:
    stopword_key = frozenset(ROUTING_STOPWORDS if stopwords is None else stopwords)
    return set(_routing_tokens_cached(value, stopword_key))


@message_cache(maxsize=8192)
def _routing_tokens_cached(value: str, stopwords: frozenset[str]) -> frozenset[str]:
    tokens: set[str] = set()
    for raw_token in routing_terms(value):
        for token in (raw_token, *raw_token.split("-")):
            if len(token) >= 3 and token not in stopwords:
                tokens.add(token)
    return frozenset(tokens)


def contains_cue_phrase(message: str, phrases: tuple[str, ...]) -> bool:
    """Some phrase occurs in `message`, lower-cased and accent-folded, or with every non-alphanumeric removed."""
    text = _cue_text(message)
    compact = _compact_cue_text(text)
    return any(
        _cue_text(phrase) in text or _compact_cue_text(_cue_text(phrase)) in compact
        for phrase in phrases
    )


@message_cache(maxsize=4096)
def _cue_text(message: str) -> str:
    lowered = message.strip().lower()
    if lowered.isascii():
        return lowered
    folded = "".join(
        character for character in unicodedata.normalize("NFKD", lowered) if not unicodedata.combining(character)
    )
    return folded


@message_cache(maxsize=4096)
def _compact_cue_text(text: str) -> str:
    return "".join(character for character in text if character.isalnum())
