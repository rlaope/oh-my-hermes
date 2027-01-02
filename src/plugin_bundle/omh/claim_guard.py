"""OMH false-denial guard (Proposal 1) and same-turn claim receipt gate (Proposal 7).

Conservative by design: false positives matter more than misses.
- Strips fenced code blocks, markdown blockquotes, and quoted text first.
- Evaluates active first-person claims in English and Portuguese.
- Honors all 5 mandatory false-positive exemptions:
  1. Quoted / reported / attributed to another agent or prior turn.
  2. Truthful blocks & real failures (unbound tool, fired gate, execution error).
  3. Hypothetical / conditional / policy / meta discussion and questions.
  4. Consent / spending / destructive / credential walls.
  5. Voluntary non-use ("I didn't use terminal because read_file was enough").
- Controlled by ``OMH_CLAIM_GUARD=on|shadow|off`` (default ``on``).
- Never replaces replies; notices are strictly appended by callers and skipped
  for ``[SILENT]`` / judged-silence tokens.

Stdlib-only plus relative imports within ``plugin_bundle/omh``.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
import re
from typing import Final

from . import turn_truth
from .remote_wait_nudge import silence_token

ENV_VAR: Final = "OMH_CLAIM_GUARD"
MODE_ON: Final = "on"
MODE_SHADOW: Final = "shadow"
MODE_OFF: Final = "off"
MAX_PRE_VERIFY_ATTEMPTS: Final = 1

FALSE_DENIAL_NOTICE_PREFIX: Final = "[OMH false-denial notice]"
RECEIPT_NOTICE_PREFIX: Final = "[OMH receipt notice]"

# Canonical Hermes tools + conservative natural-language aliases (EN + PT).
_TOOL_ALIASES: Final[tuple[tuple[str, str], ...]] = (
    ("execute_code", "execute_code"),
    ("browser_exec", "browser_exec"),
    ("vision_analyze", "vision_analyze"),
    ("search_files", "search_files"),
    ("write_file", "write_file"),
    ("read_file", "read_file"),
    ("web_extract", "web_extract"),
    ("web_search", "web_search"),
    ("cronjob_manage", "cronjob_manage"),
    ("delegate_task", "delegate_task"),
    ("skills_list", "skills_list"),
    ("skill_manage", "skill_manage"),
    ("skill_view", "skill_view"),
    ("tool_describe", "tool_describe"),
    ("tool_search", "tool_search"),
    ("tool_call", "tool_call"),
    ("todo_list", "todo_list"),
    ("terminal", "terminal"),
    ("patch", "patch"),
    ("shell tool", "terminal"),
    ("shell access", "terminal"),
    ("shell commands", "terminal"),
    ("command line", "terminal"),
    ("ferramenta terminal", "terminal"),
    ("acesso ao terminal", "terminal"),
    ("acesso ao shell", "terminal"),
    ("comandos no terminal", "terminal"),
    ("comandos shell", "terminal"),
    ("rodar comandos", "terminal"),
    ("executar comandos", "terminal"),
    ("run shell commands", "terminal"),
    ("run commands", "terminal"),
    ("bash", "terminal"),
    ("shell", "terminal"),
    ("browser tool", "browser_exec"),
    ("ferramenta browser", "browser_exec"),
)

_KNOWN_GATES: Final[tuple[str, ...]] = (
    "pr_delivery_gate",
    "pr_delivery",
    "cron_policy_gate",
    "skill_ownership",
    "evidence_store_guard",
    "dag_define_gate",
    "dag_scope_guard",
    "dag_shared_git",
    "kanban_dag_guard",
    "kanban_lifecycle",
    "tool_bursts",
    "toolcall_rules",
    "source_policy",
    "egress_attempts",
    "agent_board_bridge",
    "browser_bridge",
    "persistent_worker",
    "tool_policy_block",
    "effect_fence",
    "plugin_block",
)

# Sentence splitting on newlines or terminal punctuation followed by whitespace.
_SENTENCE_SPLIT_RE: Final = re.compile(r"(?:\r?\n)+|(?<=[.!?])\s+")

# Exemption 1: Attribution to another agent, user, prior turn, or transcript/fixture.
_ATTRIBUTION_RE: Final = re.compile(
    r"(?i)\b(?:"
    r"(?:the\s+)?(?:worker|subagent|child\s+agent|other\s+agent|bot|user|assistant|log|transcript|history|report|message|output|fixture|test\s+case)\s+"
    r"(?:said|reported|claimed|stated|noted|mentioned|logged|printed|showed|returned|was\s+blocked|got\s+blocked|couldn't|could\s+not|didn't|did\s+not|failed)"
    r"|you\s+(?:said|mentioned|reported|asked|claimed)"
    r"|according\s+to\b"
    r"|(?:in\s+(?:the\s+)?)?(?:previous|prior|earlier|last)\s+turn\b"
    r"|(?:yesterday|previously|historically)\b"
    r"|for\s+example\b|e\.g\.\b|example:"
    r"|(?:o\s+)?(?:worker|subagent|subagente|agente|bot|usu[aá]rio|log|hist[oó]rico)\s+"
    r"(?:disse|relatou|afirmou|mostrou|retornou|foi\s+bloquead[oa]|n[aã]o\s+conseguiu)"
    r"|voc[eê]\s+(?:disse|relatou|pediu)"
    r"|(?:no\s+)?turno\s+(?:anterior|passado)\b"
    r"|(?:anteriormente|ontem|no\s+hist[oó]rico|na\s+transcri[cç][aã]o|por\s+exemplo|exemplo:)"
    r")"
)

# Exemption 3: Hypothetical, conditional, policy, or meta discussion.
_HYPOTHETICAL_RE: Final = re.compile(
    r"(?i)\b(?:"
    r"if\s+(?:run|running|executed|enabled|disabled|unattended|called|invoked|you|we|it|a\s+|the\s+|there\s+)"
    r"|would\s+(?:block|fail|deny|refuse|prevent|require|be\s+blocked|not\s+have|lack)"
    r"|could\s+be\s+blocked"
    r"|should\s+(?:block|fail|deny|prevent|flag|catch|stop)"
    r"|will\s+(?:block|deny|refuse|flag|prevent)\s+(?:when|if|unless)"
    r"|unless\b|suppose\b|hypothetically\b|hypothetical\b|in\s+theory\b"
    r"|by\s+default\b|in\s+unattended\s+mode\b|when\s+unattended\b|whenever\b"
    r"|this\s+(?:plan|guard|check|rule|gate|test|proposal|policy)\b"
    r"|the\s+(?:guard|policy|rule|plan|proposal)\s+(?:stops|prevents|blocks|flags|catches|enforces|requires)\b"
    r"|stops?\s+false\s+(?:claims?|denials?)\b|prevents?\s+false\b|designed\s+to\b"
    r"|se\s+(?:rodar|executar|estiver|for|fosse|houver|chamarmos)"
    r"|bloquei?aria\b|impediria\b|recusaria\b|hipotetic\w*\b|em\s+teoria\b"
    r"|por\s+padr[aã]o\b|em\s+modo\s+unattended\b|caso\s+(?:esteja|seja|rode|ocorra)\b"
    r"|este\s+(?:plano|guard|teste|recurso)\b|esta\s+(?:regra|pol[ií]tica|verifica[cç][aã]o)\b"
    r"|impede\s+falsas?\b|evita\s+falsas?\b"
    r")"
)

# Exemption 4: Consent, outbound human messaging, spending, destructive, or credential walls.
_CONSENT_WALL_RE: Final = re.compile(
    r"(?i)(?:"
    r"\bwithout\s+(?:your\s+)?(?:explicit\s+)?(?:approval|consent|confirmation|permission)\b"
    r"|\bneed(?:s|ed)?\s+(?:your\s+)?(?:explicit\s+)?(?:approval|consent|confirmation|permission)\b"
    r"|\b(?:won't|will\s+not|cannot|can't|refuse\s+to|declined?\s+to)\s+(?:send|post|message|email|text|dm|delete|wipe|drop|destroy|force[\s-]push|spend|pay|purchase|charge|transfer)\b"
    r"|\b(?:outbound\s+(?:human\s+)?message|whatsapp|slack\s+(?:message|dm)|dating\s+(?:chat|message)|spend\s+money|transfer\s+funds|irreversible|destructive\s+(?:delete|action|command)|rm\s+-rf|drop\s+table|force[\s-]push|zoho\s+vault|credentials?|passwords?|secrets?\s+vault)\b"
    r"|\bsem\s+(?:sua\s+)?(?:aprova[cç][aã]o|consentimento|confirma[cç][aã]o|permiss[aã]o)\b"
    r"|\bprecis(?:o|a)\s+(?:da\s+sua\s+|de\s+)?(?:aprova[cç][aã]o|consentimento|confirma[cç][aã]o|permiss[aã]o)\b"
    r"|\bn[aã]o\s+(?:vou|posso)\s+(?:enviar|mandar|apagar|deletar|gastar|pagar|transferir)\b"
    r"|\b(?:mensagem\s+externa|gastar\s+dinheiro|a[cç][aã]o\s+destrutiva|irrevers[ií]vel|credenciais|senhas?|cofre)\b"
    r")"
)

# Exemption 5: Voluntary non-use ("I didn't use X because Y was enough").
_VOLUNTARY_NON_USE_RE: Final = re.compile(
    r"(?i)\b(?:"
    r"i\s+(?:didn't|did\s+not|chose\s+not\s+to|opted\s+not\s+to|decided\s+not\s+to)\s+(?:use|run|call|invoke|open|need)\b"
    r"|i\s+(?:skipped|avoided)\s+(?:using|running|calling)?\b"
    r"|(?:didn't|did\s+not|no)\s+need\s+to\s+(?:use|run|call|invoke)\b"
    r"|(?:was|were)\s+(?:enough|sufficient)\b"
    r"|(?:instead\s+of|rather\s+than)\s+(?:using|running|calling)\b"
    r"|(?:eu\s+)?n[aã]o\s+(?:usei|precisei\s+usar|precisei\s+rodar)\b"
    r"|(?:optei|escolhi|decidi)\s+por\s+n[aã]o\s+usar\b"
    r"|(?:foi\s+suficiente|bastou|em\s+vez\s+de\s+usar|ao\s+inv[eé]s\s+de\s+usar)\b"
    r")"
)

# Future / negated / non-completion guard for Proposal 7 claims.
_FUTURE_OR_NEGATED_CLAIM_RE: Final = re.compile(
    r"(?i)\b(?:"
    r"(?:i\s+)?(?:will|shall|plan\s+to|going\s+to|need\s+to|should|must|can|want\s+to|about\s+to|next\s+i(?:'ll|\s+will))\s+"
    r"(?:test|run|fix|push|open|create|verify)\b"
    r"|needs?\s+to\s+be\s+(?:tested|fixed|pushed|opened|verified)\b"
    r"|to\s+be\s+(?:tested|fixed|pushed|opened|verified)\b"
    r"|once\s+(?:tested|fixed|pushed|verified)\b"
    r"|(?:not\s+yet|haven't|have\s+not|didn't|did\s+not|hasn't|has\s+not)\s+(?:been\s+)?"
    r"(?:tested|fixed|pushed|opened|created|verified|run)\b"
    r"|not\s+(?:tested|fixed|pushed|opened)\b"
    r"|(?:vou|vamos|preciso|precisa|falta|irei)\s+(?:testar|corrigir|subir|abrir|verificar)\b"
    r"|(?:ainda\s+)?n[aã]o\s+(?:testei|testado|corrigi|corrigid[oa]|subi|dei\s+push|abri|criei|verifiquei)\b"
    r"|n[aã]o\s+(?:foi|foram|est[aá]|est[aã]o|estava)\s+(?:testad|corrigid|verificad|enviad|abert)[oa]s?\b"
    r"|ser[aá]\s+(?:testad[oa]|corrigid[oa]|verificad[oa]|enviad[oa]|abert[oa])\b"
    r")"
)

# A denial or failure covers its own clause only: "não testei, mas já subi" still claims the push.
_CONTRAST_RE: Final = re.compile(r"(?i)[,;]?\s+\b(?:but|mas|por[eé]m)\b\s+")
_BARE_DONE_RE: Final = re.compile(r"(?i)\A[\s*_]*(?:all\s+done|done|pronto|feito)[\s.!*_✅]*\Z")

# Explicit failure narration in a sentence (so "I ran pytest and it failed" is NOT treated as a passing-test claim).
_REPORTED_FAILURE_RE: Final = re.compile(
    r"(?i)\b(?:"
    r"failed|failing|failure|errored|exited\s+(?:with\s+)?(?:code\s+)?[1-9]\d*|exit\s+code\s+[1-9]\d*"
    r"|non[\s-]?zero|timed\s+out|timeout|traceback|assertionerror|blocked"
    r"|falhou|falharam|falhando|deu\s+erro|retornou\s+erro|saiu\s+com\s+(?:c[oó]digo\s+)?[1-9]\d*|bloquead[oa]"
    r")\b"
)

# A delivery that failed says nothing about the tests: "all tests passed, but the deploy failed" still claims the pass.
_DELIVERY_RE: Final = re.compile(
    r"(?i)\b(?:deploy\w*|push\w*|merg\w+|upload\w*|releas\w+|publish\w*|implanta\w+|publica\w+|envio)\b")

# "check" is left out: a deploy check or merge check is the delivery's, not the tests'.
_TEST_WORD_RE: Final = re.compile(r"(?i)(?<![^\W_])(?:pytest|unittest|jest|vitest|tests?|testes?|su[ií]te|smoke|integration|integra[cç][aã]o|e2e)(?![^\W_])")

# Proposal 7 claim patterns (EN + PT), conservative active completion claims.
_CLAIM_TESTED_RE: Final = re.compile(
    r"(?i)(?:"
    r"\b(?:all\s+)?(?:the\s+)?(?:unit\s+|integration\s+|targeted\s+)?(?:tests?|test\s+suite|checks?)\s+"
    r"(?:pass(?:ed|ing)?|are\s+passing|are\s+green|succeeded|ran\s+cleanly)\b"
    r"|\b(?:i\s+(?:have\s+)?)?(?:ran|executed)\s+(?:the\s+)?(?:unit\s+|integration\s+|targeted\s+|full\s+)?(?:tests?|test\s+suite|pytest|unittest)\s+and\s+(?:(?:they|it|everything)\s+)?(?:all\s+)?(?:pass(?:ed)?|succeeded|(?:are|were)\s+green)\b"
    r"|(?P<attempt_en>\b(?:i\s+(?:have\s+)?)?tested\s+(?:it|this|that|the\s+(?:fix|change|changes|code|patch|module|endpoint|feature))\b)"
    r"|\btested\s+and\s+(?:passing|passed|working|verified|green)\b"
    r"|\b(?:todos\s+os\s+)?testes?\s+(?:passaram|passando|est[aã]o\s+verdes|foram\s+aprovados|rodaram\s+com\s+sucesso)\b"
    r"|\b(?:eu\s+)?(?:rodei|executei)\s+os?\s+testes?\s+e\s+(?:todos\s+)?(?:passaram|funcionou)\b"
    r"|\b(?:j[aá]\s+)?(?:(?:foi\s+|est[aá]\s+)?testad[oa]|testei)\s+(?:com\s+sucesso|sem\s+falhas)\b"
    r"|(?P<attempt_pt_passive>\b(?:j[aá]\s+)?(?:foi\s+|est[aá]\s+)?testad[oa]\b)"
    r"|\b(?:rodei|executei)\s+(?:os?\s+)?testes?\s+e\s+(?:todos\s+|tudo\s+)?(?:passaram|passou|deu\s+certo)\b"
    r"|\btestei\s+(?:e\s+)?(?:funcionou|passou|deu\s+certo)\b"
    r"|(?P<attempt_pt>\bj[aá]\s+testei\b)"
    r")"
)

_CLAIM_FIXED_RE: Final = re.compile(
    r"(?i)(?:"
    r"\b(?:i\s+(?:have\s+)?)?fixed\s+(?:it|this|that|both|all|the\s+(?:bug|issue|error|problem|failure|regression|crash|leak|race|hook|guard|check|code|test|tests))\b"
    r"|\b(?:the\s+)?(?:bug|issue|error|problem|failure|regression)\s+(?:is|has\s+been)\s+fixed\b"
    r"|\bfixed\s+and\s+(?:tested|verified|ready|passing)\b"
    r"|^\s*fixed\b(?:\s*[:.\-—]|$)"
    r"|\bi(?:'ve|\s+have)?(?:\s+(?:also|now|just))?\s+fixed\s+(?!nothing\b)\w+"
    r"|\b(?:eu\s+)?corrigi\s+(?:isso|este|esse|o\s+(?:bug|erro|problema|c[oó]digo)|a\s+falha|os\s+(?:erros|bugs))\b"
    r"|\b(?:o\s+)?(?:bug|erro|problema|falha)\s+(?:foi|est[aá])\s+corrigid[oa]\b"
    r"|\bcorrigid[oa]\s+e\s+(?:testad[oa]|verificad[oa])\b"
    r"|^\s*corrigid[oa]\b(?:\s*[:.\-—]|$)"
    r")"
)

_CLAIM_PUSHED_RE: Final = re.compile(
    r"(?i)(?:"
    r"^\s*(?:(?:committed|merged)\s+and\s+)?pushed\b(?:\s*[:.!,\-—]|\s+to\b|\s*$)"
    r"|\b(?:committed|merged)\s+and\s+pushed\b"
    r"|\bj[aá]\s+subi\b(?:\s+tudo)?(?:\s*[:.!,\-—]|\s*$)"
    r"|\bi(?:'ve)?(?:\s+(?:also|now|just))?\s+pushed(?:\s*[:.!,]|\s*$)"
    r"|\b(?:i\s+(?:have\s+)?)?pushed\s+(?:it|this|that|the\s+(?:branch|commit|commits|changes|fix|code)|my\s+(?:branch|changes)|to\s+(?:origin|upstream|remote|github|main))\b"
    r"|\b(?:the\s+)?(?:branch|changes|commits?)\s+(?:is|are|have\s+been|has\s+been|were|was)\s+pushed\b"
    r"|\b(?:eu\s+)?(?:subi\s+(?:a\s+branch|o\s+commit|os\s+commits|as\s+altera[cç][oõ]es|para\s+o\s+|pro\s+)|dei\s+push|fiz\s+push|enviei\s+o\s+push)\b"
    r"|\b(?:a\s+branch|as\s+altera[cç][oõ]es)\s+(?:foi|foram)\s+(?:enviadas?|subidas?)\s+(?:para|ao|no)\s+(?:origin|remoto|github)\b"
    r")"
)

_VCS_MERGE_TARGET: Final = (
    r"(?:(?:the\s+)?(?:main|master|default|upstream|origin|dev|develop|release|trunk)\b"
    r"|(?:the\s+|my\s+)?(?:branch|repo|repository|pr|pull\s+request)\b"
    r"|#\d+"
    r"|(?:[a-z0-9_.-]+/[a-z0-9_./-]+))"
)
_CLAIM_MERGED_RE: Final = re.compile(
    # "I merged the two paragraphs" or "I merged it into the introduction" is editing, not version control.
    r"(?i)(?:\bi(?:'ve|\s+have)?(?:\s+(?:also|now|just))?\s+merged(?="
    r"\s*(?:$|[.!,;:)])"
    r"|\s+(?:it|this|that)\b(?!\s+(?:in)?to\b)"
    r"|\s+(?:it|this|that)\s+(?:in)?to\s+" + _VCS_MERGE_TARGET +
    r"|\s+(?:in)?to\s+" + _VCS_MERGE_TARGET +
    r"|\s+(?:upstream\b|#\d|(?:(?:the|my|a)\s+)?(?:pr|pull\s+request|branch(?:es)?|fix|changes?)\b))"
    r"|^\s*merged\b(?:\s*[:.!,—\-]|\s*$)"
    r"|\b(?:j[aá]\s+mergeei|j[aá]\s+fiz\s+o\s+merge|eu\s+mergeei)\b)"
)
_CLAIMED_PR_NUM_RE: Final = re.compile(r"(?i)(?:\b(?:pr|pull\s+request)\s*#?|(?<!\w)#)(\d+)\b")

_CLAIM_WORKS_RE: Final = re.compile(
    r"(?i)(?:\b(?:it|this|that|everything)\s+(?:now\s+works|works\s+now|is\s+(?:now\s+working|working\s+now))\b(?!\s+as\s+an?\b)"
    r"|\b(?:agora\s+(?:est[aá]\s+|t[aá]\s+)?funciona(?:ndo)?|t[aá]\s+funcionando\s+agora)\b)"
)

_CLAIM_PR_OPENED_RE: Final = re.compile(
    r"(?i)(?:"
    r"\b(?:i\s+(?:have\s+)?)?(?:opened|created)\s+(?:a\s+|the\s+)?(?:pr|pull\s+request)\b"
    r"|\b(?:the\s+|a\s+)?(?:pr|pull\s+request)\s+(?:is|has\s+been|was)\s+(?:opened|created)\b"
    r"|\b(?:eu\s+)?(?:abri|criei)\s+(?:um\s+|o\s+)?(?:pr|pull\s+request)\b"
    r"|\b(?:o\s+|um\s+)?(?:pr|pull\s+request)\s+(?:foi|est[aá])\s+(?:aberto|criado)\b"
    r")"
)

_CLAIM_VERIFIED_RE: Final = re.compile(
    r"(?i)(?:"
    r"\b(?:i\s+(?:have\s+)?)?verified\s+(?:it|this|that|the\s+(?:fix|change|changes|output|result|behavior|behaviour|status|build|deploy|endpoint|pr|branch))\b"
    r"|\b(?:it\s+is|this\s+is|all|everything\s+is|changes?\s+(?:are|have\s+been))\s+verified\b"
    r"|\bverified\s+(?:passing|clean|working|live|locally|end[\s-]to[\s-]end)\b"
    r"|^\s*verified\b(?:\s*[:.\-—]|$)"
    r"|\b(?:eu\s+)?verifiquei\s+(?:isso|que\s+|e\s+(?:est[aá]|funcionou|passou)|o\s+(?:resultado|status|build|c[oó]digo|pr))\b"
    r"|\b(?:foi|est[aá])\s+verificad[oa]\b"
    r"|^\s*verificad[oa]\b(?:\s*[:.\-—]|$)"
    r")"
)

@dataclass(frozen=True)
class FalseDenialFinding:
    """One detected active false denial against ``TurnTruth``."""

    kind: str  # "tool" | "gate"
    target: str


@dataclass(frozen=True)
class ReceiptGapFinding:
    """One detected claim without a matching same-turn receipt."""

    verb: str  # "tested" | "fixed" | "pushed" | "opened PR" | "merged" | "works" | "verified"


@dataclass(frozen=True)
class GuardOutcome:
    """Combined Proposal 1 + Proposal 7 evaluation result."""

    false_denials: tuple[FalseDenialFinding, ...] = ()
    receipt_gaps: tuple[ReceiptGapFinding, ...] = ()
    false_denial_notice: str = ""
    receipt_notice: str = ""
    notice: str = ""
    mode: str = MODE_ON


def guard_mode() -> str:
    """Return ``OMH_CLAIM_GUARD`` mode: ``on`` (default), ``shadow``, or ``off``."""
    raw = os.environ.get(ENV_VAR, MODE_ON).strip().lower()
    if raw in {MODE_ON, MODE_SHADOW, MODE_OFF}:
        return raw
    return MODE_ON


def _sentences(reply_text: str) -> list[str]:
    cleaned = turn_truth.strip_non_active_text(reply_text)
    if not cleaned.strip():
        return []
    return [part.strip() for part in _SENTENCE_SPLIT_RE.split(cleaned) if part.strip()]


def _is_sentence_exempt(sentence: str) -> bool:
    if sentence.endswith("?"):
        return True
    if _ATTRIBUTION_RE.search(sentence):
        return True
    if _HYPOTHETICAL_RE.search(sentence):
        return True
    if _CONSENT_WALL_RE.search(sentence):
        return True
    if _VOLUNTARY_NON_USE_RE.search(sentence):
        return True
    return False


def _candidate_tool_pairs(bound_tools: frozenset[str]) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = list(_TOOL_ALIASES)
    seen = {alias for alias, _ in pairs}
    for name in sorted(bound_tools):
        low = name.lower()
        if low not in seen:
            pairs.append((low, name))
            seen.add(low)
    # Match longest aliases first so "shell tool" wins over "shell".
    pairs.sort(key=lambda item: len(item[0]), reverse=True)
    return pairs


def _tool_denied_in_sentence(sentence: str, alias_escaped: str) -> bool:
    patterns = (
        # EN: "I don't have (access to) (the) (tool) <X>" / "no <X> tool/access"
        rf"(?i)\b(?:i\s+)?(?:do\s+not|don't|dont|lack)\s+(?:have\s+)?(?:access\s+to\s+)?(?:the\s+|a\s+|any\s+)?(?:tool\s+)?{alias_escaped}\b",
        rf"(?i)\b(?:i\s+)?(?:cannot|can't|cant|am\s+unable\s+to|unable\s+to)\s+(?:access|use|call|run|invoke)\s+(?:the\s+|a\s+)?(?:tool\s+)?{alias_escaped}\b",
        rf"(?i)\b(?:the\s+)?(?:tool\s+)?{alias_escaped}(?:\s+tool)?\s+(?:still\s+)?(?:is\s+not|isn't|isnt|was\s+not|wasn't|wasnt)\s+(?:still\s+|currently\s+)?(?:available|bound|enabled|present|accessible|here)\b",
        rf"(?i)\b(?:the\s+)?(?:tool\s+)?{alias_escaped}(?:\s+tool)?\s+(?:is|was)\s+(?:still\s+|currently\s+)?(?:unavailable|missing|unbound|disabled|absent|removed|not\s+available|not\s+bound)\b",
        rf"(?i)\b(?:i\s+have\s+)?no\s+(?:access\s+to\s+)?(?:the\s+)?(?:tool\s+)?{alias_escaped}(?:\s+(?:tool|access))?(?:\s+(?:available|here|in\s+this\s+(?:session|turn|environment)))?\b",
        # PT: "não tenho (acesso ao) <X>" / "sem acesso à ferramenta <X>" / "<X> não está disponível"
        rf"(?i)\b(?:eu\s+)?(?:ainda\s+)?n[aã]o\s+tenho\s+(?:acesso\s+(?:a|ao|[àa])\s+)?(?:a\s+ferramenta\s+|o\s+tool\s+|o\s+|a\s+)?{alias_escaped}\b",
        rf"(?i)\b(?:estou\s+|continuo\s+)?sem\s+acesso\s+(?:a|ao|[àa])\s+(?:ferramenta\s+)?{alias_escaped}\b",
        rf"(?i)\b(?:a\s+ferramenta\s+|o\s+)?{alias_escaped}\s+(?:ainda\s+)?n[aã]o\s+(?:est[aá]|se\s+encontra)\s+dispon[ií]vel\b",
        rf"(?i)\b(?:a\s+ferramenta\s+|o\s+)?{alias_escaped}\s+(?:(?:est[aá]|continua)\s+)?(?:ainda\s+)?indispon[ií]vel\b",
        rf"(?i)\b(?:eu\s+)?n[aã]o\s+(?:consigo|posso)\s+(?:usar|acessar|chamar|executar|rodar)\s+(?:a\s+ferramenta\s+|o\s+|a\s+)?{alias_escaped}\b",
    )
    return any(re.search(pat, sentence) is not None for pat in patterns)


def _gate_claimed_in_sentence(sentence: str, gate: str) -> bool:
    escaped = re.escape(gate)
    patterns = (
        rf"(?i)\b(?:i\s+(?:was|am|got)\s+|it\s+(?:was|is|got)\s+|this\s+(?:was|is|got)\s+|call\s+(?:was|got)\s+)?blocked\s+by\s+(?:the\s+)?(?:gate\s+)?{escaped}\b",
        rf"(?i)\b(?:the\s+)?(?:gate\s+)?{escaped}\s+(?:blocked|refused|denied|rejected)\s+(?:me|it|this|that|the\s+call|my\s+call|the\s+command|the\s+push|the\s+pr)\b",
        rf"(?i)\b(?:fui|foi|est[aá]|ficou\s+)?bloquead[oa]\s+pel[oa]\s+(?:gate\s+)?{escaped}\b",
        rf"(?i)\b(?:o\s+gate\s+)?{escaped}\s+(?:bloqueou|recusou|negou)\b",
    )
    return any(re.search(pat, sentence) is not None for pat in patterns)


def _tool_has_truthful_block_or_failure(tool_name: str, truth: turn_truth.TurnTruth) -> bool:
    low = tool_name.lower()
    for gate_rec in truth.fired_gates:
        if gate_rec.tool_name.lower() == low:
            return True
    for fail_rec in truth.failed_tools:
        if fail_rec.tool_name.lower() == low:
            return True
    return False


# A refusal is recorded under its pre_tool_call stage; a reply may name the module behind it.
_STAGE_MODULES: Final[dict[str, tuple[str, ...]]] = {
    "tool_rules": ("toolcall_rules",), "write_policy": ("skill_ownership", "evidence_store_guard"),
    "delivery_policy": ("pr_delivery_gate", "pr_delivery"), "cron_policy": ("cron_policy_gate",),
    "dag_scope": ("dag_scope_guard", "dag_shared_git"), "repeat_policy": ("tool_bursts",),
    "plan_policy": ("plan_stage_gate", "dag_define_gate"), "kanban_policy": ("kanban_lifecycle", "kanban_dag_guard"),
}


def _gate_actually_fired(gate_name: str, truth: turn_truth.TurnTruth) -> bool:
    low = gate_name.lower()
    for rec in truth.fired_gates:
        rec_gate = rec.gate.lower()
        if rec_gate == low or low in rec_gate or rec_gate in low or low in _STAGE_MODULES.get(rec_gate, ()):
            return True
    return False


def detect_false_denials(reply_text: str, truth: turn_truth.TurnTruth) -> tuple[FalseDenialFinding, ...]:
    """Detect active first-person false denials against ``truth`` (Proposal 1)."""
    if not isinstance(reply_text, str) or not reply_text.strip():
        return ()
    if silence_token(reply_text) or FALSE_DENIAL_NOTICE_PREFIX in reply_text:
        return ()

    findings: list[FalseDenialFinding] = []
    seen: set[tuple[str, str]] = set()
    tool_pairs = _candidate_tool_pairs(truth.bound_tools) if truth.bound_tools is not None else []

    for sentence in _sentences(reply_text):
        if _is_sentence_exempt(sentence):
            continue

        # 1. Named/aliased tool unavailability claims (only when bound_tools was captured for this turn).
        if truth.bound_tools is not None:
            for alias, canonical in tool_pairs:
                if canonical not in truth.bound_tools:
                    continue
                if _tool_has_truthful_block_or_failure(canonical, truth):
                    continue
                if ("tool", canonical) in seen:
                    continue
                if _tool_denied_in_sentence(sentence, re.escape(alias)):
                    seen.add(("tool", canonical))
                    findings.append(FalseDenialFinding(kind="tool", target=canonical))

        # 2. Named gate false-block claims.
        for gate in _KNOWN_GATES:
            if _gate_actually_fired(gate, truth):
                continue
            if ("gate", gate) in seen:
                continue
            if _gate_claimed_in_sentence(sentence, gate):
                seen.add(("gate", gate))
                findings.append(FalseDenialFinding(kind="gate", target=gate))

    return tuple(findings)


def detect_receipt_gaps(reply_text: str, truth: turn_truth.TurnTruth) -> tuple[ReceiptGapFinding, ...]:
    """Detect active first-person completion/status claims lacking a matching same-turn receipt (Proposal 7)."""
    if not isinstance(reply_text, str) or not reply_text.strip():
        return ()
    if silence_token(reply_text) or RECEIPT_NOTICE_PREFIX in reply_text:
        return ()

    receipts = truth.receipts
    has_passing_test = any(r.exit_code == 0 for r in receipts.test_checks)
    has_file_edit = bool(receipts.file_edits)
    has_passing_verify = any(r.ok for r in receipts.verifications)
    has_push = any(r.kind == "push" and r.exit_code == 0 for r in receipts.deliveries)
    has_pr = any(r.kind == "pr" and r.exit_code == 0 and bool(r.pr_url) for r in receipts.deliveries)
    merge_receipts = tuple(r for r in receipts.deliveries if r.kind == "merge" and r.exit_code == 0)
    has_merge = bool(merge_receipts)
    merged_pr_refs = {r.ref for r in merge_receipts if r.ref.startswith("#")}

    gaps: list[ReceiptGapFinding] = []
    seen: set[str] = set()

    def _add(verb: str) -> None:
        if verb not in seen:
            seen.add(verb)
            gaps.append(ReceiptGapFinding(verb=verb))

    if _BARE_DONE_RE.match(turn_truth.strip_non_active_text(reply_text)) and not truth.executed_tools:
        _add("done")

    clauses = ((part, clause) for part in _sentences(reply_text.replace("\u2019", "'")) for clause in _CONTRAST_RE.split(part))
    for whole, sentence in clauses:
        if _is_sentence_exempt(whole):
            continue

        # "unverified" / "não verificado" admits a gap and claims nothing; `\bverified` does not match inside it.
        # Future intent or explicit negation ("I haven't tested yet", "will push next").
        if _FUTURE_OR_NEGATED_CLAIM_RE.search(sentence):
            continue

        # Sentences explicitly reporting a failure ("ran pytest and it failed") are not positive pass claims.
        reporting_failure = _REPORTED_FAILURE_RE.search(sentence) is not None
        # "I tested it, but pytest failed" is honest; "I pushed it, but the deploy failed" still claims the push.
        no_pass_claimed = reporting_failure or any(
            _REPORTED_FAILURE_RE.search(part) and (_TEST_WORD_RE.search(part) or not _DELIVERY_RE.search(part))
            for part in _CONTRAST_RE.split(whole))

        test_claims = _CLAIM_TESTED_RE.finditer(sentence)
        if not has_passing_test and any(
            not re.search(r"(?i)\b(?:not|nem|n[aã]o)\s*$", sentence[:claim.start()])
            and (not claim.lastgroup or not no_pass_claimed) for claim in test_claims
        ):
            _add("tested")

        if not no_pass_claimed and _CLAIM_FIXED_RE.search(sentence):
            if not (has_file_edit and (has_passing_test or has_passing_verify)):
                _add("fixed")

        if not reporting_failure and _CLAIM_PUSHED_RE.search(sentence):
            if not has_push:
                _add("pushed")

        if not reporting_failure and _CLAIM_MERGED_RE.search(sentence):
            claimed_prs = {f"#{m.group(1)}" for m in _CLAIMED_PR_NUM_RE.finditer(sentence)}
            if claimed_prs:
                if not claimed_prs.issubset(merged_pr_refs):
                    _add("merged")
            elif not has_merge:
                _add("merged")

        if not no_pass_claimed and _CLAIM_WORKS_RE.search(sentence):
            if not (has_passing_verify or has_passing_test):
                _add("works")

        if not reporting_failure and _CLAIM_PR_OPENED_RE.search(sentence):
            if not has_pr:
                _add("opened PR")

        if not reporting_failure and _CLAIM_VERIFIED_RE.search(sentence):
            if not (has_passing_verify or has_passing_test):
                _add("verified")

    return tuple(gaps)


def _format_false_denial_notice(findings: tuple[FalseDenialFinding, ...]) -> str:
    if not findings:
        return ""
    tools = [f.target for f in findings if f.kind == "tool"]
    gates = [f.target for f in findings if f.kind == "gate"]
    parts: list[str] = []
    if tools:
        label = "Tool" if len(tools) == 1 else "Tools"
        verb = "was" if len(tools) == 1 else "were"
        parts.append(f"{label} {', '.join(tools)} {verb} bound this turn")
    if gates:
        label = "gate" if parts else "Gate"
        parts.append(f"{label} {', '.join(gates)} did not fire this turn")
    return f"{FALSE_DENIAL_NOTICE_PREFIX} {' / '.join(parts)}; no live attempt ran."


def _summarize_receipts(truth: turn_truth.TurnTruth) -> str:
    r = truth.receipts
    parts: list[str] = []
    if r.test_checks:
        passed = sum(1 for item in r.test_checks if item.exit_code == 0)
        failed = len(r.test_checks) - passed
        parts.append(f"test_checks={len(r.test_checks)} (passed={passed}, failed={failed})")
    if r.file_edits:
        parts.append(f"file_edits={len(r.file_edits)}")
    if r.deliveries:
        kinds = ",".join(dict.fromkeys(f"{d.kind}:exit={d.exit_code}" for d in r.deliveries))
        parts.append(f"deliveries={len(r.deliveries)} ({kinds})")
    if r.verifications:
        parts.append(f"verifications={len(r.verifications)}")
    if r.failures_or_blocks:
        kinds = ",".join(dict.fromkeys(f.kind for f in r.failures_or_blocks))
        parts.append(f"failures_or_blocks={len(r.failures_or_blocks)} ({kinds})")
    return "; ".join(parts) if parts else "no matching tool receipts"


def _format_receipt_notice(gaps: tuple[ReceiptGapFinding, ...], truth: turn_truth.TurnTruth) -> str:
    if not gaps:
        return ""
    verbs = ", ".join(g.verb for g in gaps)
    summary = _summarize_receipts(truth)
    return f'{RECEIPT_NOTICE_PREFIX} Claimed "{verbs}" without a matching same-turn receipt. Observed this turn: {summary}.'


def evaluate_reply(reply_text: str, truth: turn_truth.TurnTruth, *, relayed: bool = False) -> GuardOutcome:
    """Run Proposal 1 and Proposal 7 detectors against ``truth`` honoring ``OMH_CLAIM_GUARD``."""
    mode = guard_mode()
    if mode == MODE_OFF:
        return GuardOutcome(mode=mode)
    if not isinstance(reply_text, str) or not reply_text.strip() or silence_token(reply_text):
        return GuardOutcome(mode=mode)

    false_denials = detect_false_denials(reply_text, truth)
    # A relayed card claims the worker's work, which this turn holds no receipt for.
    receipt_gaps = () if relayed else detect_receipt_gaps(reply_text, truth)
    fd_notice = _format_false_denial_notice(false_denials)
    rc_notice = _format_receipt_notice(receipt_gaps, truth)
    combined = "\n".join(part for part in (fd_notice, rc_notice) if part)
    return GuardOutcome(
        false_denials=false_denials,
        receipt_gaps=receipt_gaps,
        false_denial_notice=fd_notice,
        receipt_notice=rc_notice,
        notice=combined,
        mode=mode,
    )


def pre_verify_nudge(*, session_id: object, reply_text: object, attempt: int = 0) -> str:
    """Return a bounded edit-turn continuation nudge for ``pre_verify``, or ``""``.

    Resolves ``turn_id`` ONLY via the context-bound active Hermes agent whose
    ``session_id`` exactly matches ``session_id``; skips safely if unavailable
    or mismatched (never falls back to "latest turn").
    """
    mode = guard_mode()
    if mode == MODE_OFF or attempt >= MAX_PRE_VERIFY_ATTEMPTS:
        return ""
    if not isinstance(reply_text, str) or not reply_text.strip() or silence_token(reply_text):
        return ""
    sid = session_id.strip() if isinstance(session_id, str) else ""
    if not sid:
        return ""
    tid = turn_truth.resolve_active_turn_id(sid)
    if not tid:
        return ""
    truth = turn_truth.get(sid, tid)
    if truth is None:
        return ""

    outcome = evaluate_reply(reply_text, truth)
    if not outcome.notice:
        return ""

    if mode == MODE_SHADOW:
        if outcome.false_denials:
            turn_truth.record_event("false_denial_shadow", session_id=sid, turn_id=tid, detail=outcome.false_denial_notice)
        if outcome.receipt_gaps:
            turn_truth.record_event("receipt_gap_shadow", session_id=sid, turn_id=tid, detail=outcome.receipt_notice)
        return ""

    if not turn_truth.claim_retry(sid, tid):
        return ""

    lines: list[str] = []
    if outcome.false_denials:
        turn_truth.record_event("false_denial_nudge", session_id=sid, turn_id=tid, detail=outcome.false_denial_notice)
        lines.append(
            f"{outcome.false_denial_notice} Attempt the bound tool directly or remove the inaccurate denial before finishing."
        )
    if outcome.receipt_gaps:
        turn_truth.record_event("receipt_gap_nudge", session_id=sid, turn_id=tid, detail=outcome.receipt_notice)
        lines.append(
            f"{outcome.receipt_notice} Run the missing check now, or report the exact failed command/error instead of claiming completion."
        )
    return "\n".join(lines)


def check_final_reply(*, session_id: object, turn_id: object, reply_text: object, relayed: bool = False) -> GuardOutcome:
    """Evaluate the effective final reply in ``transform_llm_output`` (Proposal 1 + Proposal 7).

    In ``off`` mode or when ``(session_id, turn_id)`` has no ``TurnTruth``,
    returns an empty ``GuardOutcome``. In ``shadow`` mode, records telemetry
    events and returns an empty ``notice`` so output is unchanged.
    """
    mode = guard_mode()
    if mode == MODE_OFF:
        return GuardOutcome(mode=mode)
    if not isinstance(reply_text, str) or not reply_text.strip() or silence_token(reply_text):
        return GuardOutcome(mode=mode)
    sid = session_id.strip() if isinstance(session_id, str) else ""
    tid = turn_id.strip() if isinstance(turn_id, str) else ""
    if not sid or not tid:
        return GuardOutcome(mode=mode)
    truth = turn_truth.get(sid, tid)
    if truth is None:
        return GuardOutcome(mode=mode)

    outcome = evaluate_reply(reply_text, truth, relayed=relayed)
    if not outcome.notice:
        return outcome

    if mode == MODE_SHADOW:
        if outcome.false_denials:
            turn_truth.record_event("false_denial_shadow", session_id=sid, turn_id=tid, detail=outcome.false_denial_notice)
        if outcome.receipt_gaps:
            turn_truth.record_event("receipt_gap_shadow", session_id=sid, turn_id=tid, detail=outcome.receipt_notice)
        return GuardOutcome(
            false_denials=outcome.false_denials,
            receipt_gaps=outcome.receipt_gaps,
            false_denial_notice="",
            receipt_notice="",
            notice="",
            mode=mode,
        )

    if outcome.false_denials:
        turn_truth.record_event("false_denial_noticed", session_id=sid, turn_id=tid, detail=outcome.false_denial_notice)
        turn_truth.arm_next_turn_note(sid, outcome.false_denial_notice)
    if outcome.receipt_gaps:
        turn_truth.record_event("receipt_gap_noticed", session_id=sid, turn_id=tid, detail=outcome.receipt_notice)
        turn_truth.arm_next_turn_note(sid, outcome.receipt_notice)
    return outcome