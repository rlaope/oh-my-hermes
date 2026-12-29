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
from itertools import filterfalse
from threading import local
from typing import Any
import hashlib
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
_REPEAT_TEXT_LIMIT = 65536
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


def message_cache(
    *, maxsize: int, request_maxsize: int = 16, text_size: Callable[..., int] | None = None,
    repeat: Callable[[str, Any], Callable[[str], Any] | None] | None = None,
):
    """An LRU for a message-first function, with request-only reuse of long text.

    Composite keys supply their text size, including any original hidden by
    masking. A zero maxsize keeps even short reads request-local. cache_info
    and cache_parameters describe the process LRU only.

    A few pure readers can project a result without keeping the message.
    Give each of those readers one extra slot keyed by the digest and its
    small scalar options. Publish key and renderer together so concurrent
    calls can evict one another but can never read each other's answer.
    """
    request_limit = min(maxsize, request_maxsize) if maxsize else request_maxsize

    def decorate(function):
        persistent = lru_cache(maxsize=maxsize)(function)
        first_parameter = function.__code__.co_varnames[0]
        last = [None]

        @wraps(function)
        def read(*args, **kwargs):
            if text_size is None:
                size = len(args[0] if args else kwargs[first_parameter])
            else:
                size = text_size(*args, **kwargs)
            if maxsize and size <= _PROCESS_TEXT_LIMIT:
                return persistent(*args, **kwargs) if kwargs else persistent(*args)
            invoke = function
            caches = getattr(_request, "caches", None)
            if caches is not None:
                invoke = caches.get(function)
                if invoke is None:
                    invoke = caches[function] = lru_cache(maxsize=request_limit)(function)
            if (
                repeat is not None and not kwargs and args and type(args[0]) is str
                and _PROCESS_TEXT_LIMIT < len(args[0]) <= _REPEAT_TEXT_LIMIT
                and all(type(arg) in (int, bool) or (type(arg) is str and len(arg) <= 128) for arg in args[1:])
            ):
                message = args[0]
                key = (hashlib.sha256(message.encode("utf-8", "surrogatepass")).digest(), *args[1:])
                # A concurrent clear replaces the slot. An in-flight reader
                # can finish its call, but cannot refill the cleared cache.
                slot = last
                hit = slot[0]
                if hit is not None and hit[0] == key:
                    return hit[1](message)
                value = invoke(*args)
                render = repeat(message, value)
                slot[0] = (key, render) if render is not None else None
                return value
            return invoke(*args, **kwargs)

        def clear():
            nonlocal last
            last = [None]
            persistent.cache_clear()
            cache = getattr(_request, "caches", {}).get(function)
            if cache is not None:
                cache.cache_clear()

        read.cache_info = persistent.cache_info
        read.cache_parameters = persistent.cache_parameters
        read.cache_clear = clear
        return read

    return decorate


@message_cache(maxsize=0)
def _drop_combining(decomposed: str) -> str:
    """Several folds reach the same decomposed text. Share only that exact step."""
    return "".join(filterfalse(unicodedata.combining, decomposed))


@message_cache(maxsize=8192)
def fold_for_match(value: str) -> str:
    """NFKC, case-folded, with combining marks dropped: the fold every routing matcher compares in."""
    if type(value) is str and value.isascii():
        folded = value.casefold()
        return value if value == folded else folded
    normalized = unicodedata.normalize("NFKC", value).casefold()
    if type(normalized) is str and normalized.isascii():
        return normalized
    decomposed = unicodedata.normalize("NFKD", normalized)
    return _drop_combining(decomposed)


def normalized_phrase(value: str) -> str:
    return fold_for_match(value)


def routing_terms(value: str) -> set[str]:
    return set(_routing_terms_cached(value))


@message_cache(maxsize=8192)
def _routing_terms_cached(value: str) -> frozenset[str]:
    return _terms_for_fold(fold_for_match(value))


@message_cache(maxsize=0)
def _terms_for_fold(folded: str) -> frozenset[str]:
    # Different reader inputs (original, case-folded, localized) often
    # reduce to the same text. Keep this second key only during a turn.
    terms: set[str] = set()
    for raw_token in TOKEN_RE.findall(folded):
        token = raw_token.strip("-")
        if token and token not in terms:
            terms.add(token)
            if "-" in token:
                terms.update(part for part in token.split("-") if part)
    return frozenset(terms)


def routing_tokens(value: str, *, stopwords: set[str] | frozenset[str] | None = None) -> set[str]:
    stopword_key = frozenset(ROUTING_STOPWORDS if stopwords is None else stopwords)
    return set(_routing_tokens_cached(value, stopword_key))


@message_cache(maxsize=8192)
def _routing_tokens_cached(value: str, stopwords: frozenset[str]) -> frozenset[str]:
    # Terms already include the parts of every hyphenated token.
    terms = _routing_terms_cached(value)
    omit = {term for term in terms if len(term) < 3 or term in stopwords}
    return terms - omit if omit else terms


def contains_cue_phrase(message: str, phrases: tuple[str, ...]) -> bool:
    """Some phrase occurs in `message`, lower-cased and accent-folded, or with every non-alphanumeric removed."""
    return _contains_folded_cue(_cue_text(message), phrases)


def _contains_folded_cue(text: str, cues: tuple[str, ...]) -> bool:
    """`contains_cue_phrase`'s match: the cue in the text, or with every space and mark taken out of both."""
    compact = _compact_cue_text(text)
    for cue in cues:
        phrase = _cue_text(cue)
        if phrase in text or _compact_cue_text(phrase) in compact:
            return True
    return False


@message_cache(maxsize=4096)
def _cue_text(message: str) -> str:
    lowered = message.strip().lower()
    if lowered.isascii():
        return message if lowered == message else lowered
    return _drop_combining(unicodedata.normalize("NFKD", lowered))


_ASCII_SEPARATORS = {i: None for i in range(128) if not chr(i).isalnum()}


@message_cache(maxsize=4096)
def _compact_cue_text(text: str) -> str:
    if text.isascii():
        return text.translate(_ASCII_SEPARATORS)
    return re.sub(r"[\W_]+", "", text)
