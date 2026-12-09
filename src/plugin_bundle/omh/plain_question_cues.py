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
import unicodedata

_MAX_WORDS = 20
_MAX_HANGUL_CHARS = 40
_MAX_JAPANESE_CHARS = 50
_MAX_CHINESE_CHARS = 45
_MAX_FOLLOWUP_CHARS = 140

_HANGUL_RE = re.compile(r"[\uac00-\ud7a3]")
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_WORD_RE = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
_LATIN_WORD_RE = re.compile(r"[^\W\d_]+(?:['-][^\W\d_]+)*", re.UNICODE)
_SENTENCE_BREAK_RE = re.compile(r"[.!?]\s+\S|[\u3002\uff01\uff1f]\s*(?![\u3002\uff01\uff1f」』）】\"'”’\s])\S")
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

_JAPANESE_QUESTION_CUES = (
    "とは", "って何", "ってなに", "なんですか", "何ですか", "違い", "どう違う", "どういう意味", "意味",
)
_JAPANESE_WORK_CUES = (
    "ファイル", "コード", "リポジトリ", "レポ", "ログ", "エラー", "プロジェクト", "添付",
    "サーバー", "ビルド", "デプロイ", "論文", "修正", "直して", "作って", "書いて", "作成",
    "レビュー", "マージ", "テスト", "実装", "更新", "削除", "確認して", "調べて", "分析",
    "計画", "要約", "返信", "クレーム", "契約", "リスク", "障害", "タイムアウト", "原因",
    "報告", "ドキュメント", "資料", "仕様", "本番", "顧客", "提案", "比較",
    "この", "その", "あの", "私の", "うちの", "現在", "今",
)

_CHINESE_QUESTION_CUES = (
    "是什么", "什么是", "什么意思", "区别", "差异", "怎么理解", "如何理解", "有什么用",
)
_CHINESE_WORK_CUES = (
    "文件", "档案", "檔案", "代码", "程式碼", "仓库", "日志", "报错", "错误", "錯誤", "项目",
    "附件", "服务器", "构建", "部署", "论文", "修复", "修復", "修改", "重构", "审查", "合并",
    "测试", "实现", "更新", "删除", "检查", "排查", "分析", "计划", "故障", "线上", "复盘",
    "报告", "報告", "总结", "總結", "合同", "合約", "风险", "風險", "接口", "超时", "帮我",
    "写", "生成", "解决", "原因", "文档", "資料", "并", "並", "顺便", "順便",
    "这个", "那个", "我的", "我们的", "当前", "现在",
)

# European Latin-script concept questions (Spanish, French, German, Portuguese, Italian).
# Anchored at the start of the sentence with a word boundary so English fallthrough cannot match
# prefixes (e.g. "Explicating...") or mid-sentence quotes ("translate was ist passiert").
_LATIN_MULTI_OPENER_RE = re.compile(
    r"^(?:qué es|que es|cuál es|cual es|explica|explícame|diferencia entre"
    r"|qu'est-ce|explique|différence entre|quelle est|c'est quoi"
    r"|was ist|erkläre|erklär|unterschied zwischen|wie funktioniert"
    r"|o que é|qual é|diferença entre"
    r"|cos'è|che cos'è|spiega|differenza tra)\b",
    re.IGNORECASE,
)
_LATIN_MULTI_WORK_WORDS = frozenset(
    {
        # Spanish
        "yo", "mi", "mis", "nos", "nosotros", "nuestro", "nuestra", "este", "esta", "estos", "estas",
        "ese", "esa", "archivo", "código", "codigo", "repositorio", "error", "fallo", "fallido",
        "incidente", "despliegue", "migración", "migracion", "estado", "actual", "producción", "produccion",
        "arregla", "arreglar", "corrige", "corregir", "redacta", "redactar", "revisa", "revisar",
        "implementa", "implementar", "despliega", "desplegar", "analiza", "analizar", "resume", "resumir",
        "adjunto", "documento", "contrato", "artículo", "articulo", "servidor", "proyecto", "postmortem",
        # French
        "je", "mon", "ma", "mes", "nous", "notre", "nos", "ce", "cet", "cette", "ces",
        "fichier", "dépôt", "depot", "erreur", "panne", "incident", "déploiement", "deploiement",
        "statut", "actuel", "production", "corrige", "corriger", "répare", "repare", "réparer",
        "rédige", "redige", "rédiger", "implémente", "implemente", "déploie", "deploie", "déployer",
        "analyse", "analyser", "résume", "résumer", "pièce", "contrat", "serveur", "projet", "post-mortem",
        # German
        "ich", "mein", "meine", "meiner", "meinem", "meinen", "wir", "uns", "unser", "unsere",
        "diese", "dieser", "dieses", "diesen", "diesem", "datei", "fehler", "vorfall", "ausfall",
        "anwendung", "aktuell", "bereitstellung", "behebe", "beheben", "fixe", "prüfe", "pruefe", "prüfen",
        "schreibe", "schreiben", "implementiere", "implementieren", "baue", "bauen", "analysiere",
        "zusammenfassen", "projekt", "vertrag", "anhang", "papier",
        # Portuguese / Italian
        "eu", "meu", "minha", "nós", "nosso", "nossa", "esse", "essa", "arquivo", "corrija", "corrigir",
        "escreva", "escrever", "revisar", "io", "mio", "mia", "noi", "nostro", "questo", "questa",
        "correggi", "correggere", "scrivi", "scrivere", "controlla", "progetto",
    }
)

# Explicit in-session recall-question shapes across languages (gated on `not is_first_turn`).
# Deliberately never matches bare temporal words ("before", "earlier", "again", "antes", "prima",
# "nochmal", "もう一度", "아까", "방금") that appear in ordinary work requests.
_FOLLOWUP_RECALL_RE = re.compile(
    r"\b(?:what did you (?:just )?(?:say|mean|mention|explain)"
    r"|(?:can|could) you remind me what"
    r"|remind me what (?:you|we) (?:said|mentioned|decided|discussed|agreed)"
    r"|what was (?:that|the \S+) (?:you (?:said|mentioned)|again)"
    r"|repeat (?:that|what you (?:just )?(?:said|explained))"
    r"|say that again)\b"
    r"|(?:아까|방금|위에서|앞서)\s*(?:말한|설명한|알려준|얘기한|언급한|답한|했던)"
    r"|(?:아까|방금|위에서)\s*(?:그거|그게|그\s*\S+)\s*(?:뭐였|왜|다시)"
    r"|(?:뭐였지|뭐라고\s*했)"
    r"|(?:さっき|先ほど|さきほど|前に|上で)(?:言った|説明した|話した|答えた|述べた)"
    r"|(?:刚才|刚刚|之前|上面)(?:说|讲|提|解释|回答)(?:的|过|了)"
    r"|\b(?:qué|que) dijiste (?:antes|más arriba)\b"
    r"|\brecuérdame (?:qué|que) dijiste\b"
    r"|\bqu'as-tu dit (?:plus tôt|avant)\b"
    r"|\brappelle-moi ce que tu as dit\b"
    r"|\bwas hast du (?:vorhin|eben|gerade)(?:\s+\S+){0,3} (?:gesagt|erklärt)\b"
    r"|\bo que você disse antes\b"
    r"|\bcosa hai detto prima\b",
    re.IGNORECASE,
)
_FOLLOWUP_WORK_ACTION_RE = re.compile(
    r"\b(?:fix(?:ed|es|ing)?|patch(?:ed|es|ing)?|edit(?:ed|ing|s)?|writ(?:e|es|ing)|rewrit(?:e|es|ing)"
    r"|build(?:ing|s)?|run(?:ning|s)?|execut(?:e|ed|es|ing)|deploy(?:ed|ing|s)?|merg(?:e|ed|es|ing)"
    r"|commit(?:ted|ting|s)?|push(?:ed|es|ing)?|review(?:ed|ing|s)?|audit(?:ed|ing|s)?"
    r"|debug(?:ged|ging|s)?|refactor(?:ed|ing|s)?|migrat(?:e|ed|es|ing|ion)|updat(?:e|ed|es|ing)"
    r"|delet(?:e|ed|es|ing)|remov(?:e|ed|es|ing)|creat(?:e|ed|es|ing)|implement(?:ed|ing|s)?"
    r"|verif(?:y|ied|ies|ying)|check(?:ed|ing|s)?|inspect(?:ed|ing|s)?|search(?:ed|es|ing)?"
    r"|grep(?:ped|ping|s)?|read(?:ing|s)?|open(?:ed|ing|s)?|test(?:ed|ing|s)?"
    r"|draft(?:ed|ing|s)?|summariz(?:e|ed|es|ing)|summaris(?:e|ed|es|ing)|compar(?:e|ed|es|ing)"
    r"|plan(?:ned|ning|s)?|prepar(?:e|ed|es|ing)|triag(?:e|ed|es|ing)|propos(?:e|ed|es|ing)"
    r"|recommend(?:ed|ing|s)?|repl(?:y|ied|ies|ying)|generat(?:e|ed|es|ing)|produc(?:e|ed|es|ing)"
    r"|mak(?:e|es|ing)|analy[sz](?:e|ed|es|ing)|flag(?:ged|ging|s)?|send(?:ing|s)?"
    r"|retr(?:y|ied|ies|ying)|translat(?:e|ed|es|ing)|design(?:ed|ing|s)?|add(?:ed|ing|s)?"
    r"|remember(?:ed|ing|s)?|anonymiz(?:e|ed|es|ing)|upload(?:ed|ing|s)?|continu(?:e|ed|es|ing)"
    r"|email(?:ed|ing|s)?|mail(?:ed|ing|s)?|fil(?:e|ed|es|ing)|ticket(?:s)?|jira|slack)\b"
    r"|고쳐|고치|수정|편집|구현|실행|점검|확인해|머지|커밋|푸시|배포|테스트|리뷰|검토|분석|찾아봐|읽어봐|열어봐|삭제"
    r"|요약|작성|답장|해결|정리|만들어|짜줘|써줘|계획|보내|슬랙|지라"
    r"|修正|直して|編集|実装|実行|確認して|マージ|デプロイ|テスト|レビュー|調べて|読んで|削除|作って|書いて|要約|ビルド|分析|送って"
    r"|修复|修復|修改|编辑|实现|运行|执行|检查|合并|部署|测试|审查|排查|查找|读取|删除|写|总结|總結|生成|解决|重构|发|發",
    re.IGNORECASE,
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
    text = unicodedata.normalize("NFC", message).strip()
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
    if _KANA_RE.search(text):
        return _plain_japanese(text)
    if _CJK_RE.search(text):
        return _plain_chinese(text)
    if lowered.isascii() and _plain_english(lowered, words):
        return True
    return _plain_latin_multilingual(lowered)


def session_followup_question(message: str) -> bool:
    """True for a short, work-free follow-up asking about what was already discussed earlier in this session.

    Callers gate this on ``not is_first_turn`` so turn-1 prompts are never treated as in-session recall.
    Fails closed on URLs, file paths, code fences, multi-sentence prompts, agent vocabulary, or any
    work/edit/check/action verb or multilingual work cue.
    """
    if not message or "\n" in message or "\r" in message:
        return False
    text = unicodedata.normalize("NFC", message).strip()
    if not text or len(text) > _MAX_FOLLOWUP_CHARS:
        return False
    if _WORK_SHAPE_RE.search(text) or _SENTENCE_BREAK_RE.search(text):
        return False
    if text.startswith("/"):
        return False
    lowered = text.lower().replace("\u2019", "'")
    words = set(_WORD_RE.findall(lowered))
    if words & _AGENT_VOCABULARY:
        return False
    if _FOLLOWUP_WORK_ACTION_RE.search(text):
        return False
    latin_words = set(_LATIN_WORD_RE.findall(lowered))
    if latin_words & (_LATIN_MULTI_WORK_WORDS - {"ce", "este", "esta", "ese", "esa", "diese", "dieser", "dieses", "questo", "questa", "esse", "essa"}):
        return False
    return bool(_FOLLOWUP_RECALL_RE.search(text))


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
    text = unicodedata.normalize("NFC", message).strip().lower().replace("\u2019", "'")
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


def _plain_japanese(text: str) -> bool:
    if len(text) > _MAX_JAPANESE_CHARS:
        return False
    if any(cue in text for cue in _JAPANESE_WORK_CUES):
        return False
    ascii_words = set(_WORD_RE.findall(text.lower()))
    if ascii_words & (_WORK_VERBS | _WORK_NOUNS | _NON_DEFINITION_WORDS):
        return False
    return any(cue in text for cue in _JAPANESE_QUESTION_CUES)


def _plain_chinese(text: str) -> bool:
    if len(text) > _MAX_CHINESE_CHARS:
        return False
    if any(cue in text for cue in _CHINESE_WORK_CUES):
        return False
    ascii_words = set(_WORD_RE.findall(text.lower()))
    if ascii_words & (_WORK_VERBS | _WORK_NOUNS | _NON_DEFINITION_WORDS):
        return False
    return any(cue in text for cue in _CHINESE_QUESTION_CUES)


def _plain_latin_multilingual(lowered: str) -> bool:
    stripped = lowered.lstrip("¿¡ ").strip()
    if not _LATIN_MULTI_OPENER_RE.match(stripped):
        return False
    words = _LATIN_WORD_RE.findall(stripped)
    if not words or len(words) > _MAX_WORDS:
        return False
    word_set = set(words)
    if word_set & (_WORK_OWNERS | _DEICTICS | _WORK_VERBS | _WORK_NOUNS | _LATIN_MULTI_WORK_WORDS | _NON_DEFINITION_WORDS):
        return False
    return True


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
