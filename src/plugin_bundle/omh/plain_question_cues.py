"""When a message is a plain knowledge question: one short sentence, no work object.

"Explain TCP vs UDP briefly" or "클로저가 뭐야?" asks the model to answer from
what it knows. The skill catalog's words ("explain", "review", "merge") also
appear in such questions, so a token-only match would hang a workflow on a
message that has no work in it. This predicate is the one place that says
"plain question"; the per-turn candidate line (`skill_shortlist`) and the route
hint's cue rules (`awareness`) stand down when the relevant concept shape holds.
A token-only match is suppressed for a plain question; a whole cue phrase is
also suppressed for an explicit definition or comparison, not live or status work.
A closed bare-noun definition may name a tool (CI, Claude Code) or a task noun
(review, plan) without requesting that task or changing the user's setup.

It fails closed: a message is plain only in a few concept shapes, and every
work or status question keeps its hint. A message is plain only when all of
these hold:

- one line (no newline anywhere in the raw message), one sentence, at most 20
  words (English) or 40 characters (Hangul);
- no URL, file path (POSIX or a Windows drive), code fence, backtick, or
  `#<number>`;
- no first or second person work owner (I, my, me, we, our, us; 내, 제, 우리);
- no OMH or agent vocabulary (omh, hermes, skill, workflow, agent, codex, ci,
  pr, ...), read as Latin words in either language;
- English: it opens with a concept cue (explain, what, what's, define,
  describe, difference, meaning, "best way"), optionally after "quick
  question", a greeting, please, or "can you" / "could you" followed by
  explain, describe, define or tell; and it names no deictic work object
  (this, these, my, our, attached, ... followed within three words by paper,
  pdf, file, code, repo, pr, log, trace, error, project, ...);
- Hangul: it carries a concept cue (뭐야, 차이, 설명해줘, 알려줘, 방법, ...)
  and no status or task word (지금, 됐, 했어, 찾아, 점검, 상태, 고쳐, ...),
  no deictic, and no work noun.

Only words are read, on a message already capped in length. Stdlib only.
"""

from __future__ import annotations

import re

_MAX_WORDS = 20
_MAX_HANGUL_CHARS = 40

_HANGUL_RE = re.compile(r"[\uac00-\ud7a3]")
_WORD_RE = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
_SENTENCE_BREAK_RE = re.compile(r"[.!?]\s+\S")
# A URL, a file path (a slash between word characters, a dotted file name with
# a known extension, a home or relative prefix, a Windows drive), a code fence
# or backtick, or an issue / PR number.
_WORK_SHAPE_RE = re.compile(
    r"https?://|www\.|`|#\d"
    r"|(?:^|\s)(?:~|\.{1,2})?/\S"
    r"|\w/\w"
    r"|[A-Za-z]:\\"
    r"|\b\w+\.(?:py|js|ts|tsx|jsx|json|ya?ml|toml|md|txt|csv|pdf|rs|go|java|sh|c|cpp|h|rb|sql)\b",
    re.IGNORECASE,
)

_LEAD_FILLERS = (
    "quick question:",
    "quick question",
    "hey,",
    "hey",
    "hi,",
    "hi",
    "hello,",
    "hello",
    "please",
    "pls",
)
# "can you explain ..." is a concept request; "can you do ..." is work.
_COURTESY_OPENERS = ("can you", "could you", "would you", "will you")
_COURTESY_VERBS = frozenset({"explain", "describe", "define", "tell"})
_QUESTION_OPENERS = frozenset(
    {"explain", "what", "what's", "whats", "define", "describe", "difference", "meaning"}
)
# A person who owns the work: "my CI", "should we", "for us".
_WORK_OWNERS = frozenset({"i", "i'm", "my", "me", "we", "our", "us", "ours"})
# OMH and agent vocabulary: a question about these is about the user's setup.
_AGENT_VOCABULARY = frozenset(
    {
        "omh", "hermes", "skill", "skills", "workflow", "workflows", "agent", "agents", "codex", "claude",
        "ulw", "dag", "plugin", "plugins", "gateway", "cron", "ci", "pr", "prs",
    }
)
# A task verb anywhere after the opener turns the question into work: "explain
# the outage and write a postmortem", "explain how to fix the deployment",
# "what should go in the launch announcement".
_WORK_VERBS = frozenset(
    {
        "fix", "fixes", "fixing", "repair", "patch", "draft", "write", "rewrite", "produce", "create", "make",
        "build", "generate", "implement", "flag", "reply", "respond", "recommend", "plan", "prepare", "review",
        "audit", "debug", "deploy", "migrate", "refactor", "update", "summarize", "summarise", "triage",
        "investigate", "diagnose", "resolve", "compare", "analyze", "analyse", "estimate", "propose", "should",
    }
)
_DEICTICS = frozenset({"this", "these", "that", "those", "my", "our", "attached", "your", "its", "their"})
_WORK_NOUNS = frozenset(
    {
        "paper", "papers", "pdf", "pdfs", "file", "files", "code", "codebase", "repo", "repos", "repository",
        "pr", "prs", "log", "logs", "trace", "traceback", "error", "errors", "project", "projects",
        "ci", "build", "pipeline", "server", "service", "app", "bug", "issue", "function", "script",
        "query", "config", "test", "tests", "branch", "commit", "diff", "deck", "doc", "docs",
        "document", "dataset", "data", "spreadsheet", "screenshot", "image", "email", "ticket",
        "arxiv", "stack", "crash", "output", "report", "database", "schema", "module", "class",
        "refactor",
    }
)
_DEICTIC_WINDOW = 3

# These words ask for a changing state or work queue, not the meaning of a noun.
_NON_DEFINITION_WORDS = frozenset({
    "current", "now", "rn", "today", "tomorrow", "forecast", "price", "time",
    "status", "progress", "result", "results", "doing", "next", "pending",
    "deadline", "latest", "upcoming", "remaining", "outstanding", "queue",
})

_HANGUL_QUESTION_CUES = (
    "뭐야", "뭐예요", "뭐에요", "뭔가요", "뭐임", "무엇인가", "차이", "설명해줘", "설명해 줘", "알려줘", "방법",
)
# A status check or a task: "어디까지 됐어?", "지금 뭐하고 있는지 알려줘".
_HANGUL_STATUS_CUES = (
    "지금", "됐", "했어", "했나", "찾아", "점검", "상태", "이상해", "고쳐", "만들어",
    # Task verbs: "고객 불만 요약하고 답장 방법 알려줘".
    "요약", "작성", "답장", "수정", "정리", "써줘", "짜줘", "계획", "리뷰", "검토", "분석", "해결", "고치",
)
_HANGUL_WORK_NOUNS = (
    "논문", "파일", "코드", "레포", "리포", "로그", "에러", "오류", "프로젝트", "첨부", "스택",
    "서버", "빌드", "배포",
)
_HANGUL_DEICTIC_RE = re.compile(r"(?:^|\s)(?:이|저|그|우리|내|제)(?:\s|$)|(?:^|\s)(?:우리|내가|제가)")
_HANGUL_CONCRETE_RE = re.compile(
    r"첨부|진행\s*중|현재|오늘|(?:^|\s)(?:내|제|우리)(?:코드|파일|서버|레포|프로젝트)"
)

# A bare tool/term can be a definition without an article. Do not admit an
# arbitrary remainder after "what is": "the CI pipeline outcome" is work.
_BARE_DEFINITION_TERMS = frozenset({
    "ci", "claude code", "codex", "code review", "cron job", "threat modeling",
    "threat model", "stride analysis", "trust boundary", "incident commander",
    "war room", "design system", "media input", "empty catch", "risk analysis", "exchange rate",
})


_DEFINITION_DOMAINS = frozenset({
    "domain-driven design", "project management", "an old vcr", "baseball",
    "interface design", "a wildfire",
})
_HANGUL_DEFINITION_TERMS = frozenset({
    "디자인 시스템", "클로드 코드", "위협 모델", "보안 위협 모델", "배포 파이프라인",
})


def _definition_subject(subject: str) -> bool:
    """Only known concept subjects; an article is not evidence of noun-phrase intent."""
    parts = re.split(r" (?:in|on|during) ", subject, maxsplit=1)
    if len(parts) == 2 and parts[1] not in _DEFINITION_DOMAINS:
        return False
    term = re.sub(r"^(?:a|an) ", "", parts[0])
    return term in _BARE_DEFINITION_TERMS


def _english_definition_shape(text: str) -> bool:
    text = text.rstrip("?.!")
    match = re.fullmatch(r"(?:what is |what's |define )([\w -]+)", text)
    if match:
        return _definition_subject(match[1])
    match = re.fullmatch(r"explain what ([\w -]+) (?:is|does)", text)
    if match:
        return _definition_subject(match[1])
    match = re.fullmatch(r"what does ([\w -]+?) do( (?:in|on|during) [\w -]+)?", text)
    if match:
        return _definition_subject(match[1] + (match[2] or ""))
    match = re.fullmatch(r"(?:explain|describe) the meaning of ([\w -]+)", text)
    if match:
        return _definition_subject(match[1])
    match = re.fullmatch(r"(?:explain|describe) the difference between ([\w -]+) and ([\w -]+)", text)
    return bool(match and _definition_subject(match[1]) and _definition_subject(match[2]))


def plain_question(message: str) -> bool:
    """True for a one-sentence knowledge question with no work object."""
    if not message or "\n" in message or "\r" in message:
        return False
    text = message.strip()
    if not text or len(text) > 200:
        return False
    if _WORK_SHAPE_RE.search(text) or _SENTENCE_BREAK_RE.search(text):
        return False
    lowered = text.lower().replace("\u2019", "'")
    words = _WORD_RE.findall(lowered)
    if _bare_concept_definition(lowered, words):
        return True
    if any(word in _AGENT_VOCABULARY for word in words):
        return False
    if _HANGUL_RE.search(text):
        return _plain_hangul(text)
    return _plain_english(lowered, words)


def _bare_concept_definition(text: str, words: list[str]) -> bool:
    """A closed noun definition can name a tool or a task noun without requesting it.

    This alternative still reads the raw, bounded work shape in plain_question.
    It never admits owners, deictic work objects, status, or a second task clause.
    In a definition, review and plan may be nouns; repair and delivery verbs may not.
    """
    if len(words) > _MAX_WORDS or set(words) & (_WORK_OWNERS | _DEICTICS):
        return False
    if set(words) & (_WORK_VERBS - {"review", "plan"}):
        return False
    if set(words) & (_NON_DEFINITION_WORDS | {"and", "then", "can", "could", "would", "to"}):
        return False
    if _HANGUL_RE.search(text):
        if len(text) > _MAX_HANGUL_CHARS or _HANGUL_DEICTIC_RE.search(text) or _HANGUL_CONCRETE_RE.search(text):
            return False
        if any(cue in text for cue in _HANGUL_STATUS_CUES):
            return False
        match = re.fullmatch(
            r"([\w -]+?)(?:이|가|은|는)\s*(?:뭐야|뭐예요|뭐에요|뭔가요|무엇인가요)[?？.!]*", text
        )
        return bool(match and match[1].strip() in (_BARE_DEFINITION_TERMS | _HANGUL_DEFINITION_TERMS))
    return _english_definition_shape(text)


def definition_question(message: str) -> bool:
    """A plain definition asks about a concept, not work named by a cue phrase.

    Keep live lookups and status questions out: the broader plain-question
    predicate admits some of them, and their phrase hints are intentional.
    """
    if not plain_question(message):
        return False
    text = message.strip().lower().replace("\u2019", "'")
    words = _WORD_RE.findall(text)
    if set(words) & (_NON_DEFINITION_WORDS | _DEICTICS | _WORK_OWNERS):
        return False
    if _HANGUL_CONCRETE_RE.search(text):
        return False
    # "Define a design system for the checkout page" names a deliverable.
    # Ambiguous qualified definitions keep the existing phrase hint.
    if words[:1] == ["define"] and set(words) & {"for", "in", "on", "with", "using", "to"}:
        return False
    if _bare_concept_definition(text, words):
        return True
    return _english_definition_shape(text)


def _plain_hangul(text: str) -> bool:
    if len(text) > _MAX_HANGUL_CHARS:
        return False
    if any(noun in text for noun in _HANGUL_WORK_NOUNS) or any(cue in text for cue in _HANGUL_STATUS_CUES):
        return False
    if _HANGUL_DEICTIC_RE.search(text) or _HANGUL_CONCRETE_RE.search(text):
        return False
    return any(cue in text for cue in _HANGUL_QUESTION_CUES)


def _plain_english(lowered: str, all_words: list[str]) -> bool:
    if not lowered.isascii() or any(word in _WORK_OWNERS for word in all_words):
        return False
    stripped = lowered
    for _ in range(2):
        for filler in _LEAD_FILLERS:
            if stripped.startswith(filler) and not stripped[len(filler) : len(filler) + 1].isalnum():
                stripped = stripped[len(filler) :].lstrip(" ,:")
                break
    words = _WORD_RE.findall(stripped)
    if not words or len(words) > _MAX_WORDS:
        return False
    if len(words) > 2 and " ".join(words[:2]) in _COURTESY_OPENERS:
        if words[2] not in _COURTESY_VERBS:
            return False
    elif words[0] == "best":
        if words[1:2] != ["way"]:
            return False
    elif words[0] not in _QUESTION_OPENERS:
        return False
    if any(word in _WORK_VERBS for word in words[1:]):
        return False
    for index, word in enumerate(words):
        if word in _DEICTICS and any(
            following in _WORK_NOUNS for following in words[index + 1 : index + 1 + _DEICTIC_WINDOW]
        ):
            return False
    return True
