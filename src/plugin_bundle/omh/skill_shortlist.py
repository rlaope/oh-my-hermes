"""Name the skills a turn's request may want, from the catalog's own words.

The rule table in `awareness.py` names a workflow only when a message says one
of its cue phrases, and a person who does not know a skill's vocabulary
describes the situation instead ("our week-one retention dropped"). Measured
on a live model, that table named the intended skill for 14% of paraphrased
work requests, while a BM25 ranking over each skill's name, triggers,
situations, and description held it in its top four for most of them.

This module is that ranking, read from `tools/skill_shortlist.json`, which
`omh docs skill-shortlist` writes from the catalog. The bundle cannot import
`omh` (`tests/test_plugin_bundle_standalone.py`), so it shares `text_fold.routing_terms`
with the router and repeats `omh.routing.lexical_shortlist.lexical_terms`
(stemmer included), and every
word list comes from the sidecar. `tests/test_skill_shortlist_sidecar.py` holds the two rankings
equal. A missing or unreadable sidecar ranks nothing, so the turn gets no line.

ASCII letter-and-digit words are ranked as above. Korean is ranked a second
way, on the syllable bigrams of the Hangul triggers the catalog already
carries (`omh.routing.lexical_shortlist.hangul_terms`, repeated here as
`hangul_terms`), with its own admission floor (`hangul_skill_candidates`); a
message the ASCII ranking admits keeps the ASCII line. Any other script is
dropped, so a message written wholly in it gets no line.

What reaches the model is one line of candidates, and only when the request
reads as work: see `skill_candidates_for_turn`. The line names skills the
model may load; it selects nothing and loads nothing. It is shown once per
session per candidate set (`claim_candidate_line`).
"""

from __future__ import annotations

from collections import Counter, OrderedDict
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import re
import threading
import unicodedata

from . import runtime_paths
from .hermes_session_commands import NATIVE_LOOP_CADENCE_HINT_KEY
from .pi_family_names import SCORING_ONLY_LEXICAL_TERMS
from .plain_question_cues import plain_question, session_followup_question
from .reference_regions import executable_routing_text
from .text_fold import message_cache, fold_for_match as _fold, routing_terms as _routing_terms

SIDECAR_PATH = Path(__file__).resolve().parent / "tools" / "skill_shortlist.json"
SCHEMA_VERSION = "omh_skill_shortlist_index/v1"

_HANGUL_RUN_RE = re.compile(r"[\uac00-\ud7a3]+")
_HANGUL_REQUEST_ENDING = "줘"

MAX_CANDIDATES = 3
# How many of the ranking's head can open the line. A skill further down that
# shares one ordinary word with the message is not evidence the message is work.
ADMISSION_HEAD = 3
# The line opens on a head skill with at least this many anchor words, or ...
ADMISSION_MIN_ANCHORS = 2
# ... with one anchor word and a score this high. Measured on the tuning sets
# (2026-09-26): everyday messages full of skill-ish words ("plan my weekend",
# "the doctor said") reach a skill on one common anchor such as `week`, `day`
# or `doctor` at scores 5-9; a work request that names its situation in one
# rare word ("postmortem", "churn") scores above 10.
ADMISSION_SINGLE_ANCHOR_SCORE = 10.0

# The Hangul line opens on a head skill of the Hangul ranking whose anchor
# bigrams sit in at least this many words of the message, at this score or
# above -- or in one word, at the single-word score. Measured on the tuning
# sets (2026-09-26, 40 Korean work requests and 40 everyday Korean messages,
# own words): everyday Korean reaches a skill on one word ("날씨", "같이",
# "감사", or "다이어트" sharing two bigrams with "다이어그램") at scores below
# 7, while a work request names its situation in two words or more ("빌드
# 실패", "고객 피드백") and scores 6.5-36.
HANGUL_ADMISSION_MIN_WORDS = 2
HANGUL_ADMISSION_SCORE_FLOOR = 6.0
HANGUL_ADMISSION_SINGLE_WORD_SCORE = 10.0

# A request this short in content words is a greeting, a thanks, or a reply.
_MIN_CONTENT_TERMS = 3
# Direct factual questions: one sentence that opens like one. A lookup the
# model answers from what it knows needs no skill line.
_FACTUAL_OPENERS = (
    "what is ",
    "what's ",
    "what are ",
    "what was ",
    "what were ",
    "what does ",
    "who is ",
    "who was ",
    "who wrote ",
    "who invented ",
    "when is ",
    "when was ",
    "when did ",
    "where is ",
    "where was ",
    "why is ",
    "why do ",
    "why does ",
    "how many ",
    "how much ",
    "how far ",
    "how old ",
    "how long ",
    "how do you say ",
)
_FACTUAL_MAX_WORDS = 14
_SENTENCE_BREAK_RE = re.compile(r"[.!?\n]\s+\S")
# Conversational requests, wherever they sit in the message: entertainment
# (a joke, a poem, a story, a movie or book to recommend) and asking for
# personal advice or support. Each is a kind of request, not a topic word, so
# "a joke about secret tokens" and "a movie about hackers and security" stay
# conversation even though their topic words reach a skill.
_CONVERSATIONAL_REQUEST_RE = re.compile(
    r"\b(?:jokes?|poems?|haikus?|riddles?|limericks?)\b"
    r"|\b(?:tell|write) me a (?:\w+ )?story\b"
    r"|\brecommend (?:me )?(?:a |an |some )?(?:\w+ ){0,2}"
    r"(?:movies?|films?|books?|novels?|songs?|albums?|podcasts?|shows?|tv series|games?|restaurants?)\b"
    r"|\bany advice\b"
    r"|\bi(?:'m| am)? feel(?:ing)? (?:so |really |a bit |kind of )?"
    r"(?:stressed|sad|lonely|anxious|tired|down|nervous|overwhelmed|bored|happy|burned out|burnt out)\b"
    r"|\bhow do i feel\b"
)

# Skills the line never names. `jev-*` skills send data off the machine and
# are reached only by naming Jev; `maestro` (`ulw-maestro`) is the lane for a
# coding owner the person already chose, never a suggestion.
_NEVER_LISTED_PREFIX = "jev-"
_NEVER_LISTED = frozenset({"maestro"})

# The route hint's id for a message that names its workflow. The person chose;
# a list of alternatives would argue with them.
_DIRECT_INVOCATION_HINT_ID = "direct_workflow_invocation"
# The goal loop's canonical name. A loop on a timer is Hermes' native `/loop`,
# so the line leaves it off where the route hint already did.
_GOAL_LOOP_SKILL = "loop"


@dataclass(frozen=True)
class _Skill:
    name: str
    label: str
    situation: str
    weights: dict[str, float]
    length: float
    anchors: frozenset[str]
    hangul: frozenset[str]
    hangul_anchors: frozenset[str]


@dataclass(frozen=True)
class _Index:
    skills: tuple[_Skill, ...]
    idf: dict[str, float]
    average_length: float
    k1: float
    b: float
    score_floor: float
    stopwords: frozenset[str]
    stem_exceptions: frozenset[str]
    hangul_idf: dict[str, float]
    hangul_average_length: float
    hangul_stopwords: frozenset[str]


# Cached, `None` included: a sidecar that is missing, unreadable, of another
# schema version, or malformed ranks nothing until the process restarts. The
# file ships inside the bundle, so the only repair is a new bundle, and an
# `omh update` comes with the Hermes restart that clears this cache.
@lru_cache(maxsize=1)
def _index() -> _Index | None:
    try:
        payload = json.loads(SIDECAR_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("schema_version") != SCHEMA_VERSION:
        return None
    try:
        skills: list[_Skill] = []
        document_frequency: dict[str, int] = {}
        hangul_frequency: dict[str, int] = {}
        stopwords = frozenset(str(payload["stopwords"]).split())
        stem_exceptions = frozenset(str(payload["stem_exceptions"]).split())
        for row in payload["skills"]:
            weights: dict[str, float] = {}
            for key, terms in row["terms"].items():
                for term in str(terms).split():
                    weights[term] = float(key)
            # Trigger words the sidecar never writes (an external product name,
            # `SCORING_ONLY_LEXICAL_TERMS`): the source index counts them as
            # trigger words, so they are added back here at the trigger weight.
            hidden = _scoring_only_terms(str(row["name"]), stopwords, stem_exceptions)
            for term in hidden:
                weights[term] = weights.get(term, 0.0) + _TRIGGER_FIELD_WEIGHT
            # The source sums each field's weight per term in field order; the
            # sum of the per-term totals is the same whole number.
            length = float(sum(weights.values()))
            for term in weights:
                document_frequency[term] = document_frequency.get(term, 0) + 1
            hangul = frozenset(str(row["hangul"]).split())
            for term in hangul:
                hangul_frequency[term] = hangul_frequency.get(term, 0) + 1
            skills.append(
                _Skill(
                    name=str(row["name"]),
                    label=str(row["label"]),
                    situation=str(row["situation"]),
                    weights=weights,
                    length=length,
                    anchors=frozenset(str(row["anchors"]).split()) | hidden,
                    hangul=hangul,
                    hangul_anchors=frozenset(str(row["hangul_anchors"]).split()),
                )
            )
        count = len(skills)
        idf = {
            term: math.log((count - frequency + 0.5) / (frequency + 0.5) + 1.0)
            for term, frequency in document_frequency.items()
        }
        hangul_idf = {
            term: math.log((count - frequency + 0.5) / (frequency + 0.5) + 1.0)
            for term, frequency in hangul_frequency.items()
        }
        bm25 = payload["bm25"]
        return _Index(
            skills=tuple(skills),
            idf=idf,
            average_length=sum(skill.length for skill in skills) / max(count, 1),
            k1=float(bm25["k1"]),
            b=float(bm25["b"]),
            score_floor=float(payload["score_floor"]),
            stopwords=frozenset(str(payload["stopwords"]).split()),
            stem_exceptions=frozenset(str(payload["stem_exceptions"]).split()),
            hangul_idf=hangul_idf,
            hangul_average_length=sum(len(skill.hangul) for skill in skills) / max(count, 1),
            hangul_stopwords=frozenset(str(payload["hangul_stopwords"]).split()),
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


# The names of the index `_index()` last returned, built once per index: the
# workflow-intent classifier reads them on every message (#2485 review).
_CATALOG_NAMES: list[tuple[object, frozenset[str]]] = []


def catalog_skill_names() -> frozenset[str] | None:
    """Every catalog skill's canonical name and label, or `None` without a sidecar."""
    index = _index()
    if index is None:
        return None
    if _CATALOG_NAMES and _CATALOG_NAMES[0][0] is index:
        return _CATALOG_NAMES[0][1]
    names = frozenset(name for skill in index.skills for name in (skill.name, skill.label))
    _CATALOG_NAMES[:] = [(index, names)]
    return names


def catalog_skill_labels() -> frozenset[str] | None:
    """Every catalog skill's label, the name Hermes lists it under, or `None` without a sidecar."""
    index = _index()
    if index is None:
        return None
    return frozenset(skill.label for skill in index.skills)


def catalog_skill_label(name: str) -> str:
    """The label Hermes lists the catalog skill ``name`` under, or "" for no such skill or no sidecar."""
    index = _index()
    if index is None:
        return ""
    return next((skill.label for skill in index.skills if skill.name == name), "")


# `FIELD_WEIGHTS["triggers"]` in `omh.routing.lexical_shortlist`.
_TRIGGER_FIELD_WEIGHT = 2.0


def _scoring_only_terms(skill: str, stopwords: frozenset[str], exceptions: frozenset[str]) -> frozenset[str]:
    """`lexical_shortlist.scoring_only_terms`, read without the loaded index."""
    terms: set[str] = set()
    for raw in _routing_terms(" ".join(SCORING_ONLY_LEXICAL_TERMS.get(skill, ()))):
        for part in raw.split("-"):
            if len(part) >= 2 and part.isascii() and part.isalnum() and part not in stopwords:
                terms.add(_stem(part, exceptions))
    return frozenset(terms)


def _installed(skill: _Skill, installed: frozenset[str] | None) -> bool:
    return installed is None or skill.name in installed or skill.label in installed


def _stem(token: str, exceptions: frozenset[str]) -> str:
    """`omh.routing.lexical_shortlist.stem`, repeated: the parity test holds them equal."""
    if token in exceptions:
        return token
    if len(token) > 4 and token.endswith("ies"):
        return token[:-3] + "y"
    if len(token) > 4 and token.endswith(("sses", "xes", "zes", "ches", "shes")):
        token = token[:-2]
    elif len(token) > 3 and token.endswith("s") and not token.endswith(("ss", "us", "is")):
        token = token[:-1]
    for suffix in ("ing", "ed"):
        if len(token) > len(suffix) + 3 and token.endswith(suffix):
            base = token[: -len(suffix)]
            if len(base) > 2 and base[-1] == base[-2] and base[-1] not in "lsz":
                base = base[:-1]
            token = base
            break
    if len(token) > 4 and token.endswith("e") and not token.endswith("ee"):
        token = token[:-1]
    return token


def lexical_terms(text: str) -> list[str]:
    """ASCII content words of `text`, stopworded and stemmed, in order."""
    index = _index()
    if index is None:
        return []
    terms: list[str] = []
    for raw in sorted(_routing_terms(text)):
        for part in raw.split("-"):
            if len(part) < 2 or not part.isascii() or not part.isalnum() or part in index.stopwords:
                continue
            terms.append(_stem(part, index.stem_exceptions))
    return terms


@message_cache(maxsize=1024)
def lexical_ranking(message: str) -> tuple[tuple[str, float], ...]:
    """Every catalog skill that shares a content word with `message`, best first."""
    index = _index()
    if index is None:
        return ()
    query = sorted(term for term in set(lexical_terms(message)) if term in index.idf)
    if not query:
        return ()
    scored: list[tuple[str, float]] = []
    for skill in index.skills:
        norm = index.k1 * (1.0 - index.b + index.b * skill.length / index.average_length)
        score = 0.0
        for term in query:
            frequency = skill.weights.get(term)
            if frequency:
                score += index.idf[term] * frequency * (index.k1 + 1.0) / (frequency + norm)
        if score > 0.0:
            scored.append((skill.name, round(score, 6)))
    scored.sort(key=lambda item: (-item[1], item[0]))
    return tuple(scored)


def hangul_terms(text: str) -> list[str]:
    """`omh.routing.lexical_shortlist.hangul_terms`, repeated: syllable bigrams, filler dropped."""
    index = _index()
    if index is None:
        return []
    terms: set[str] = set()
    for run in set(_HANGUL_RUN_RE.findall(unicodedata.normalize("NFKC", text))):
        for start in range(len(run) - 1):
            bigram = run[start : start + 2]
            if bigram[1] != _HANGUL_REQUEST_ENDING and bigram not in index.hangul_stopwords:
                terms.add(bigram)
    return sorted(terms)


@message_cache(maxsize=1024)
def hangul_ranking(message: str) -> tuple[tuple[str, float], ...]:
    """Every skill whose Hangul triggers share a bigram with `message`, best first.

    BM25 over each skill's trigger bigrams, one count per bigram, with the
    same constants as the ASCII ranking; ties break on the skill name.
    """
    index = _index()
    if index is None:
        return ()
    query = set(hangul_terms(message))
    if not query:
        return ()
    scored: list[tuple[str, float]] = []
    for skill in index.skills:
        shared = query & skill.hangul
        if not shared:
            continue
        norm = index.k1 * (1.0 - index.b + index.b * len(skill.hangul) / index.hangul_average_length)
        score = sum(index.hangul_idf[term] * (index.k1 + 1.0) / (1.0 + norm) for term in sorted(shared))
        scored.append((skill.name, round(score, 6)))
    scored.sort(key=lambda item: (-item[1], item[0]))
    return tuple(scored)


_REFUSE_SKILLS = re.compile(
    r"\b(?:no|without|skip|avoid|(?:do not|don['’]t|never)\s+(?:use|load|suggest|recommend))\s+"
    r"(?:(?:any|the|omh)\s+)*skills?\b|스킬(?:들)?(?:은|는|을|이|도)?\s*(?:없이|"
    r"(?:(?:추천|사용|호출)\s*)?(?:쓰지|하지|불러오지)\s*(?:마|말|않))",
    re.IGNORECASE,
)


def declines_skills(message: str) -> bool:
    """Only the person's own instruction can opt out of candidate guidance."""
    return bool(_REFUSE_SKILLS.search(executable_routing_text(message)))


def profile_suggestions(hermes_home: str | Path) -> str:
    """An optional profile scalar. Never put raw setting text on the line."""
    try:
        with (Path(hermes_home) / "config.yaml").open("rb") as stream:
            data = stream.read(1048577)
        if len(data) <= 1048576 and b"skill_suggestions" in data:
            return runtime_paths.plugin_setting_text(data.decode("utf-8"), "skill_suggestions") or ""
    except (OSError, UnicodeError, runtime_paths.RuntimeBindingError):
        pass
    return ""


def _prioritize(
    listed: list[tuple[str, str]], pins: tuple[str, ...],
) -> tuple[tuple[str, str], ...]:
    """Promote only relevant candidates, keeping the existing line cap."""
    if pins:
        rank = {label: i for i, label in enumerate(pins)}
        listed.sort(key=lambda pair: rank.get(pair[0], len(rank)))
        listed = [(label, "profile pin, " + reason if label in rank else reason) for label, reason in listed]
    return tuple(listed[:MAX_CANDIDATES])


def hangul_skill_candidates(
    message: str, *, installed: frozenset[str] | None = None, pins: tuple[str, ...] = (),
) -> tuple[tuple[str, str], ...]:
    """Up to three (skill label, situation) pairs from the Hangul ranking, or none.

    Admission: a skill in the ranking's head scores at least
    `HANGUL_ADMISSION_SCORE_FLOOR` and its anchor bigrams -- bigrams at most
    eight skills' Hangul triggers use -- sit in two words of the message, or
    in one at `HANGUL_ADMISSION_SINGLE_WORD_SCORE`. Two bigrams inside one
    word are often a spelling accident ("다이어트" and "다이어그램"). Listed are the ranked skills at that score
    with an anchor of their own, never a `_NEVER_LISTED` one, and only an
    `installed` one (see `skill_candidates`).
    """
    index = _index()
    if index is None:
        return ()
    ranking = [
        (name, score)
        for name, score in hangul_ranking(message)
        if not name.startswith(_NEVER_LISTED_PREFIX) and name not in _NEVER_LISTED
    ]
    if not ranking or ranking[0][1] < HANGUL_ADMISSION_SCORE_FLOOR:
        return ()
    by_name = {skill.name: skill for skill in index.skills}
    # Repeated words count towards admission individually, but the anchor
    # bigrams of a word never change within the message.
    words = [(frozenset(hangul_terms(word)), n) for word, n in Counter(message.split()).items()]
    terms = frozenset(term for word, _ in words for term in word)

    def anchored(name: str) -> frozenset[str]:
        return terms & by_name[name].hangul_anchors

    def anchored_words(name: str) -> int:
        return sum(n for word, n in words if not word.isdisjoint(by_name[name].hangul_anchors))

    admitted = any(
        score >= HANGUL_ADMISSION_SCORE_FLOOR
        and (
            anchored_words(name) >= HANGUL_ADMISSION_MIN_WORDS
            or (anchored(name) and score >= HANGUL_ADMISSION_SINGLE_WORD_SCORE)
        )
        for name, score in ranking[:ADMISSION_HEAD]
    )
    if not admitted:
        return ()
    listed = [
        (by_name[name].label, by_name[name].situation)
        for name, score in ranking
        if score >= HANGUL_ADMISSION_SCORE_FLOOR and anchored(name) and _installed(by_name[name], installed)
    ]
    return _prioritize(listed, pins)


def _conversational(message: str) -> bool:
    """A greeting, a thanks, a conversational request, or a one-sentence factual question."""
    if len(set(lexical_terms(message))) < _MIN_CONTENT_TERMS:
        return True
    text = " ".join(_fold(message).replace("\u2019", "'").split())
    if _CONVERSATIONAL_REQUEST_RE.search(text):
        return True
    return (
        text.startswith(_FACTUAL_OPENERS)
        and not _SENTENCE_BREAK_RE.search(text)
        and len(text.split()) <= _FACTUAL_MAX_WORDS
    )


def skill_candidates(
    message: str, *, installed: frozenset[str] | None = None, pins: tuple[str, ...] = (),
) -> tuple[tuple[str, str], ...]:
    """Up to three (skill label, situation) pairs for a request that reads as work.

    Admission, all of it read from the catalog: the message must share an
    anchor word -- a word from a skill's name, triggers, or situations that at
    most eight skills use, minus the words the router only credits inside a
    whole phrase -- with a skill in the ranking's head, scoring at least the
    shortlist floor. One anchor is not enough on its own unless the score is
    high: everyday English shares single words with the catalog constantly.
    Listed are the ranked skills that clear the floor with an anchor of their
    own; never a `jev-*` skill or `ulw-maestro` (`_NEVER_LISTED`).

    `installed` (canonical names and labels, `installed_skills`) keeps a skill
    this home does not hold off the list; `None` lists the whole catalog.
    Admission still reads the whole catalog: whether a message reads as work
    does not depend on what is installed, and a core install then lists the
    installed skills further down rather than going quiet.
    """
    index = _index()
    if index is None:
        return ()
    ranking = [
        (name, score)
        for name, score in lexical_ranking(message)
        if not name.startswith(_NEVER_LISTED_PREFIX) and name not in _NEVER_LISTED
    ]
    if not ranking or ranking[0][1] < index.score_floor:
        return ()
    by_name = {skill.name: skill for skill in index.skills}
    terms = frozenset(lexical_terms(message))

    def anchored(name: str) -> frozenset[str]:
        return terms & by_name[name].anchors

    admitted = any(
        score >= index.score_floor
        and (
            len(anchored(name)) >= ADMISSION_MIN_ANCHORS
            or (anchored(name) and score >= ADMISSION_SINGLE_ANCHOR_SCORE)
        )
        for name, score in ranking[:ADMISSION_HEAD]
    )
    # An explicit profile preference can supply the missing rare-word
    # signal only for the strongest match. Require three distinct catalog
    # terms and the high single-anchor score. It cannot admit any neighbors.
    head, score = ranking[0]
    match = by_name[head]
    profile_match = (
        installed is not None and match.label in pins and _installed(match, installed)
        and score >= ADMISSION_SINGLE_ANCHOR_SCORE and len(terms.intersection(match.weights)) >= 3
    )
    if not admitted:
        return _prioritize([(match.label, match.situation)], pins) if profile_match else ()
    listed = [
        (by_name[name].label, by_name[name].situation)
        for name, score in ranking
        if score >= index.score_floor and (anchored(name) or (profile_match and name == head))
        and _installed(by_name[name], installed)
    ]
    return _prioritize(listed, pins)


def skill_candidates_for_turn(
    message: str,
    *,
    route_hint_payload: dict[str, object] | None = None,
    installed: frozenset[str] | None = None,
    allow_session_followup: bool = False,
    decided_workflows: tuple[str, ...] = (),
    suggestions: str = "",
) -> tuple[tuple[str, str], ...]:
    """The candidates this turn's line names, or none.

    An explicit request to avoid skills suppresses the line. Profile
    preferences affect the search results only when installation is known.
    An off setting leaves decisions alone and disables search suggestions.

    `decided_workflows` are the workflows the hook's route decided for this
    turn, its primary first, then each further hint's (the rendered hint's
    `hints`). Since F7 no route block reaches the model, so each decided
    workflow the catalog holds is named first, once, in that order, whatever
    the lexical ranking below finds; the person may have named it themselves,
    written three words, or written in a script the ranking does not read.
    Never-listed skills are named too when the route decided them. The
    lexical candidates follow, as many as the line names without a decision
    (main showed its block and this line side by side, so a decision pushes
    no lexical candidate out).

    No lexical candidates for a message that names its own workflow (the route
    hint's direct invocation). The ASCII line stands down for small talk, a conversational
    request, or a direct factual question; a message it does not admit is
    then read for Korean (`hangul_skill_candidates`). The conversational
    check reads ASCII words only, so it does not filter Korean: everyday
    Korean is kept out by the Hangul score and anchor floor alone, with no
    kind-based check for a Korean joke or venting request. When the route
    hint read the message as a loop on a timer (`NATIVE_LOOP_CADENCE_HINT_KEY`),
    the goal loop stays off the line, as it stays out of the hint.
    """
    if not message.strip() or declines_skills(message):
        return ()
    decided = decided_candidates(decided_workflows, installed)
    if suggestions.strip().lower() in {"off", "false", "no", "0"}:
        return decided
    hints = (route_hint_payload or {}).get("hints")
    if isinstance(hints, list) and any(
        isinstance(hint, dict) and hint.get("id") == _DIRECT_INVOCATION_HINT_ID for hint in hints
    ):
        return decided
    if plain_question(message) or (allow_session_followup and session_followup_question(message)):
        return decided
    text = executable_routing_text(message)
    pins: tuple[str, ...] = ()
    if installed and suggestions and len(suggestions) <= 512:
        # Canonical names and installation labels are aliases. A setting cannot
        # bypass either ranking's exclusions, anchors or admission threshold.
        names = tuple(name.strip() for name in suggestions.split(",")[:MAX_CANDIDATES])
        pins = tuple(label for label, _ in decided_candidates(names, installed))
    candidates = () if _conversational(text) else skill_candidates(text, installed=installed, pins=pins)
    if not candidates:
        candidates = hangul_skill_candidates(text, installed=installed, pins=pins)
    if (route_hint_payload or {}).get(NATIVE_LOOP_CADENCE_HINT_KEY) is True:
        index = _index()
        loop_labels = {skill.label for skill in index.skills if skill.name == _GOAL_LOOP_SKILL} if index else set()
        candidates = tuple(candidate for candidate in candidates if candidate[0] not in loop_labels)
    if decided:
        labels = {label for label, _ in decided}
        candidates = decided + tuple(c for c in candidates if c[0] not in labels)[:MAX_CANDIDATES]
    return candidates


def decided_candidates(workflows: tuple[str, ...], installed: frozenset[str] | None) -> tuple[tuple[str, str], ...]:
    """The (label, situation) pairs for the route's decided workflows, in order, once each; none outside the catalog or install."""
    index = _index()
    if index is None:
        return ()
    found: list[tuple[str, str]] = []
    for workflow in workflows:
        for skill in index.skills:
            if workflow and workflow in (skill.name, skill.label) and _installed(skill, installed):
                if (skill.label, skill.situation) not in found:
                    found.append((skill.label, skill.situation))
                break
    return tuple(found)


# The last candidate set each session was shown, so a run of work turns that
# rank the same skills carries the line once. Process-local, the way the
# board card remembers its one-shot line (`hooks/llm_hooks.py`): the awareness
# ledger keeps one route slot per session, and that slot is the route hint's.
# A Hermes restart forgets it and the next matching turn shows the line again.
_MAX_REMEMBERED_SESSIONS = 256
_shown_lock = threading.Lock()
_shown_by_session: "OrderedDict[str, str]" = OrderedDict()


def claim_candidate_line(session_id: str, candidates: tuple[tuple[str, str], ...], *, decided: int = 0) -> bool:
    """True when this session has not been shown exactly this candidate set last.

    `decided` is how many of the candidates the route decided this turn. It is
    part of what was shown: a line that only ranked `ulw-loop` does not stand
    for a turn whose route decided it, which no route block now names.
    """
    if not candidates:
        return False
    if not session_id:
        return True
    shown = "\n".join(label + ("*" if reason.startswith("profile pin, ") else "") for label, reason in candidates) + f"\ndecided={decided}"
    fingerprint = hashlib.sha256(shown.encode("utf-8")).hexdigest()
    with _shown_lock:
        if _shown_by_session.get(session_id) == fingerprint:
            return False
        _shown_by_session[session_id] = fingerprint
        _shown_by_session.move_to_end(session_id)
        while len(_shown_by_session) > _MAX_REMEMBERED_SESSIONS:
            _shown_by_session.popitem(last=False)
    return True


def reset_candidate_line_state() -> None:
    with _shown_lock:
        _shown_by_session.clear()


def skill_candidate_line(candidates: tuple[tuple[str, str], ...]) -> str:
    """One plain sentence naming the candidates by the situation each serves."""
    if not candidates:
        return ""
    options = "; ".join(f"{label} ({situation})" for label, situation in candidates)
    # The exact call form, because a model that guesses a category prefix
    # gets "not found" when the guess is wrong (`operator/omh-x` for a skill
    # filed under `reviewer/`). Hermes resolves a correct `category/name` in
    # external dirs too; the bare name is the form that cannot be wrong.
    return (
        f"Skills that may fit this request: {options}. "
        "If one matches work the user asked to do, load it with skill_view using "
        f'the exact name here, e.g. skill_view(name="{candidates[0][0]}"), '
        "with no category prefix; skip skills for simple questions or settled follow-ups."
    )


# A session that cannot call `skill_view` (`-t file,terminal`, a narrowed child) gets no candidate line,
# because that line tells the model to load a skill. Main still named the route's decision there through
# its `[OMH Route Hint]` block; F7 removed the block, so this line names the decided skills alone, with no
# loading instruction. For the gates, whose skill the session cannot open, it carries the gate's first step,
# worded from main's route rules (`reason` / `fallback_action`, awareness.py at ea8c2a2d9).
DECIDED_LINE_HEAD = "OMH routes this request to"
_GATE_FIRST_STEP = {
    "spend-gate": "before any money moves, ask the person: show the payee, the total with fees and the cap, and "
                  "wait for their typed yes",
    "workspace-file-operator": "before deleting, moving or renaming anything, ask the person: show the exact "
                               "paths and the operation and wait for their yes",
    "connector-operator": "before anything is sent, posted or changed in an outside app, or a secret is shown or "
                          "pasted anywhere, ask the person: name the target, the account and the exact payload "
                          "and wait for their yes",
    "data-share-review": "before data leaves the team, ask the person where the file goes and what the "
                         "destination needs; share only a minimized copy after its residual scan",
    "provider-profile-posture": "never print, paste or move a secret; report only whether it is present, and ask "
                                "the person before any credential changes",
}


def decided_skill_line(decided: tuple[tuple[str, str], ...], workflows: tuple[str, ...]) -> str:
    """One sentence naming the route's decided skills for a session without `skill_view`; gates add their first step."""
    if not decided:
        return ""
    names = ", ".join(f"{label} ({situation})" for label, situation in decided)
    steps = [_GATE_FIRST_STEP[w] for w in dict.fromkeys(workflows) if w in _GATE_FIRST_STEP]
    first = (" First: " + "; ".join(steps) + ".") if steps else ""
    return f"{DECIDED_LINE_HEAD}: {names}.{first}"


__all__ = [
    "ADMISSION_HEAD",
    "ADMISSION_MIN_ANCHORS",
    "ADMISSION_SINGLE_ANCHOR_SCORE",
    "DECIDED_LINE_HEAD",
    "HANGUL_ADMISSION_MIN_WORDS",
    "HANGUL_ADMISSION_SCORE_FLOOR",
    "HANGUL_ADMISSION_SINGLE_WORD_SCORE",
    "MAX_CANDIDATES",
    "catalog_skill_label",
    "catalog_skill_labels",
    "catalog_skill_names",
    "claim_candidate_line",
    "decided_candidates",
    "decided_skill_line",
    "hangul_ranking",
    "hangul_skill_candidates",
    "hangul_terms",
    "reset_candidate_line_state",
    "lexical_ranking",
    "lexical_terms",
    "skill_candidate_line",
    "skill_candidates",
    "skill_candidates_for_turn",
]
