"""Phrases `heretic` shares with other fields, and its Korean phrases.

A leaf module: the catalog reads the English phrases as the skill's own
triggers and the everyday-sense table reads them as phrases that keep the skill
only alone or beside a word of model weights, so both read one tuple.

"Uncensor this manga page", "remove censorship from the news site", "who was
the most famous heretic" and "make my reply less sycophantic" say these words
about a page, a site, a person or an email. The Korean phrases follow the same
rule (`heretic_korean_match`): "고객 거절 줄이기" is about customers, and "말투
바꿔줘" said to the assistant is about its reply.
"""

from __future__ import annotations

from .localization import normalized_phrase, phrase_is_spoken, routing_tokens

# Each one is also a trigger of the skill (`EVERYDAY_SENSE_PHRASES` withdraws
# a skill only on a phrase it claims).
HERETIC_SHARED_PHRASES = (
    "heretic",
    "uncensor",
    "uncensored",
    "uncensoring",
    "decensor",
    "decensored",
    "remove censorship",
    "remove the censorship",
    "remove refusals",
    "reduce refusals",
    "fewer refusals",
    "steering vector",
    "steering vectors",
    "activation steering",
    "reduce sycophancy",
    "less sycophantic",
)

# Words that name an ML model's weights. Only words the router keeps as tokens
# can anchor.
HERETIC_ANCHORS = frozenset(
    {
        "abliterated", "abliteration", "checkpoint", "deepseek", "gemma", "gguf", "gpt-oss", "huggingface", "llama",
        "llm", "llms", "mistral", "model", "models", "open-weight", "qwen", "safetensors", "transformer",
        "transformers", "weights",
    }
)

# Said alone they ask for this skill; beside other content they need an anchor.
_KOREAN_ALONE_PHRASES = tuple(
    normalized_phrase(p)
    for p in ("검열 제거", "검열을 제거", "검열 해제", "거절 줄이", "거절 줄여", "거절을 줄이", "거절을 줄여")
)
# Said to the assistant about its own reply as often as about a model, so they
# count only beside an anchor.
_KOREAN_ANCHORED_PHRASES = tuple(
    normalized_phrase(p)
    for p in (
        "아첨 줄이", "아첨 줄여", "아첨을 줄이", "아첨을 줄여", "말투 바꾸", "말투 바꿔", "말투를 바꾸", "말투를 바꿔",
        "학습 없이", "slop 줄이", "slop 줄여",
    )
)
_KOREAN_ANCHORS = tuple(
    normalized_phrase(p)
    for p in (
        "모델", "llm", "가중치", "오픈 웨이트", "오픈웨이트", "qwen", "llama", "gemma", "mistral", "deepseek", "gguf",
        "허깅페이스", "heretic", "abliteration",
    )
)
# "모델" inside these names a show flat, a 3D asset, a role model or a business
# model, so it anchors nothing there.
_KOREAN_MODEL = normalized_phrase("모델")
_KOREAN_NOT_A_NETWORK = tuple(
    normalized_phrase(p)
    for p in ("모델 하우스", "모델하우스", "3d 모델", "롤 모델", "롤모델", "비즈니스 모델", "패션 모델", "피팅 모델")
)
_KOREAN_FILLER = frozenset(
    routing_tokens(normalized_phrase("좀 해줘 해주세요 부탁해 부탁해요 하기 하고 싶어 싶어요 방법 어떻게"))
)


def _korean_spoken(normalized_query: str) -> tuple[list[str], list[str]]:
    alone = [p for p in _KOREAN_ALONE_PHRASES if phrase_is_spoken(normalized_query, p)]
    anchored = [p for p in _KOREAN_ANCHORED_PHRASES if phrase_is_spoken(normalized_query, p)]
    return alone, anchored


def heretic_korean_match(normalized_query: str) -> bool:
    """A Korean heretic phrase beside a word of model weights, or a refusal/censorship phrase said alone."""
    alone, anchored = _korean_spoken(normalized_query)
    if not alone and not anchored:
        return False
    other_model = any(phrase_is_spoken(normalized_query, p) for p in _KOREAN_NOT_A_NETWORK)
    if any(
        phrase_is_spoken(normalized_query, anchor)
        for anchor in _KOREAN_ANCHORS
        if not (other_model and anchor == _KOREAN_MODEL)
    ):
        return True
    if anchored:
        return False
    words = routing_tokens(" ".join(alone))
    leftover = {
        token
        for token in routing_tokens(normalized_query)
        if token not in _KOREAN_FILLER and not any(token.startswith(word) for word in words)
    }
    return not leftover


def heretic_korean_unanchored(normalized_query: str) -> bool:
    """True when a Korean heretic phrase is spoken but `heretic_korean_match` keeps it off."""
    alone, anchored = _korean_spoken(normalized_query)
    return bool(alone or anchored) and not heretic_korean_match(normalized_query)
