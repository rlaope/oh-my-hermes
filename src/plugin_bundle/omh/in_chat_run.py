"""Explicit per-chat DAG/subagent unlock for `main_session: free`.

Kanban stays the default for project work. Only a person's own explicit request
for `delegate_task`, `omh_dag`, any dag/ulw workflow, or subagents unlocks
in-chat execution for that chat's run, covering child-result turns until the
run finishes or the person asks to send it to the board.
"""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import time

from . import dag_run, dag_ulw_cues, kanban_board_reader, runtime_paths, workflow_commands
from .reference_regions import executable_routing_text
from .sqlite_readonly import connect_readonly

# Tools unlocked for an explicit in-chat DAG/subagent run (in addition to KEPT).
# Worker-only Kanban lifecycle tools (`kanban_complete`, `kanban_request_review`,
# `kanban_request_changes`) stay off the chat.
IN_CHAT_WORK = re.compile(r"execute_code|delegate_task|lsp_\w+|omh_\w+", re.IGNORECASE)

# Tools allowed on a child-result turn of an already-unlocked chat run.
# External messaging/mail/card-creation tools remain held on turns no person wrote.
_CHILD_EXACT = frozenset({
    "read_file", "search_files", "kanban_show", "kanban_list",
    "web_search", "web_extract", "skills_list", "skill_view",
    "tool_search", "tool_describe", "tool_call",
    "write_file", "patch", "terminal",
    "process_manage", "read_terminal", "close_terminal", "todo_list",
})

# Single-token inline backticks (`delegate_task`, `omh_dag`, `dag-ulw`, `ulw-work`)
# are unwrapped before `executable_routing_text` masks fenced blocks, quotes, and
# multi-word code spans.
_INLINE_TOKEN = re.compile(
    r"(?<!`)`((?:delegate_task|omh_dag|omh_todo|dag[-_ ]?ulw|ulw(?:[-_][a-z]+)?|ultrawork|dag|agents))`(?!`)",
    re.IGNORECASE,
)

_CLAUSE_SPLIT = re.compile(r"(?:\r?\n|[.;!?]+)+")
_SIGIL_LEAD = re.compile(r"^\s*(?:/|\$)(?P<name>dag[-_]?ulw|ulw(?:[-_][a-z]+)?|ultrawork|dag|agents)\b", re.IGNORECASE)
_SIGIL_CONTROL = frozenset({
    "status", "pause", "resume", "stop", "cancel", "history", "help", "?", "list", "ls", "logs", "steer", "interrupt",
})
_SIGIL_DECLINE = re.compile(r"^(?:(?:please\s+)?(?:no|not|don['’]t|do\s+not|never)\b|não\b|sem\b)", re.IGNORECASE)

_NEGATION_BEFORE = re.compile(
    r"\b(?:don['’]?t|do\s+not|never|not|no|without|avoid|skip|stop\s+using|instead\s+of|rather\s+than|"
    r"não(?:\s+(?:use|usar|rode|rodar|chame|faça|quero|precisa))?|sem)\b",
    re.IGNORECASE,
)
_INTERJECTION = re.compile(r"^\s*(?:no|nope|nah|não)\s*,\s*", re.IGNORECASE)  # "no, send it to the board" is an order
# "fix the error when calling delegate_task" describes a bug; it asks for no run.
_DESCRIBED = re.compile(r"\b(?:when|whenever|while|if)\b[^,]*$|\b(?:after|before|on|of|for|from)\s+$", re.IGNORECASE)
# "how to use subagents", "the manual says to use them": talk about a run, not an order for one.
_REPORTED = re.compile(
    r"\b(?:how|whether)\s+to\b|\b(?:says?|said|states?|mentions?|mentioned|recommends?|suggests?|suggested|told)\s+"
    r"(?:(?:me|us|you)\s+)?(?:to|that|we)\b",
    re.IGNORECASE,
)
_OR_NOT = re.compile(r"\bor\s+(?:is|are|does|do|not)\b", re.IGNORECASE)  # "can you use X or is that unsupported?"
_POLITE_REQUEST = re.compile(
    r"^\s*(?:please\s+|hey\s+|hi\s+)?(?:(?:can|could|would|will|shall)\s+(?:you|we)\b|let['’]?s\b|"
    r"pode(?:ria)?\b|consegue\b|vamos\b)",
    re.IGNORECASE,
)
_ABOUT_QUESTION = re.compile(
    r"(?:^\s*(?:what|how|why|when|where|which|who|is|are|does|did|was|were|should|would|"
    r"do\s+(?:i|you|we|they|sub[- ]?agents?|dags?|workflows?|ulw)|"
    r"tell\s+me\s+(?:about|how|why|what|when)|explain|describe|compare|difference\s+between|"
    r"o\s+que|como\s+(?:funciona|usa|usar)|por\s+que|qual)\b|"
    r"\b(?:should\s+(?:i|we)\s+use\b.+\bor\b|"
    r"what\s+(?:is|are|does|do)\s+(?:a\s+|the\s+)?(?:delegate_task|omh_dag|dag[-_ ]?ulw|ulw|ultrawork|sub[- ]?agents?)|"
    r"how\s+(?:does|do)\s+(?:the\s+)?(?:delegate_task|omh_dag|dag[-_ ]?ulw|ulw|ultrawork|sub[- ]?agents?)\s+work|"
    r"explain\s+(?:the\s+)?(?:delegate_task|omh_dag|dag[-_ ]?ulw|ulw|ultrawork|sub[- ]?agents?)|"
    r"tell\s+me\s+about\s+(?:the\s+)?(?:delegate_task|omh_dag|dag[-_ ]?ulw|ulw|ultrawork|sub[- ]?agents?)))",
    re.IGNORECASE,
)

# Explicit board handoff (ends an active in-chat unlock early).
_BOARD_REQUEST = re.compile(
    r"(?:"
    r"\b(?:send|put|move|hand|pass|route|push|throw|kick|give|take|drop|switch|go\s+back|back|revert)\s+"
    r"(?:(?:this|it|that|the\s+(?:task|work|job|rest|run))\s+)?(?:off\s+)?(?:to|on|onto|into|back\s+to)\s+"
    r"(?:the\s+)?(?:kanban\s+)?(?:board|kanban)\b|"
    r"\b(?:use|switch\s+to|do\s+(?:this|it)\s+(?:on|via|with))\s+(?:the\s+)?(?:kanban\s+)?(?:board|kanban)\b|"
    r"\b(?:the\s+)?(?:board|kanban)\s+instead\b|"
    r"\b(?:make|create|file|open|turn\s+(?:this|it)\s+into)\s+(?:a\s+)?(?:kanban\s+)?card\b|"
    r"\b(?:manda|mandar|joga|jogar|coloca|colocar|põe|por|leva|levar|passa|passar|volta|voltar)\s+"
    r"(?:(?:isso|isto|ele|ela|tudo|o\s+resto)\s+)?(?:pro|para\s+o|pra|no|ao|de\s+volta\s+(?:pro|para\s+o))\s+"
    r"(?:board|kanban)\b|"
    r"\b(?:usa|usar)\s+(?:o\s+)?(?:board|kanban)\b|"
    r"\b(?:cria|criar|faz|fazer|abre|abrir)\s+(?:um\s+)?card\b"
    r")",
    re.IGNORECASE,
)

# Targets for explicit in-chat unlock.
_TOOL_OR_WF = (
    r"(?:delegate_task|omh_dag|dag[-_ ]?ulw|ulw(?:[-_][a-z]+)?(?:\s+workflow)?|"
    r"ultrawork(?:\s+workflow)?|dag\s+(?:workflow|run|pipeline|graph))"
)
_SUBAGENT = (
    r"(?:(?:a|an|the|\d+|parallel|in[- ]chat|separate|multiple|some|background|focused|isolated)\s+)*sub[- ]?agents?"
)
_ANY_TARGET = rf"(?:{_TOOL_OR_WF}|{_SUBAGENT}|(?:a|the)\s+dag\b|dag\b)"
# "would you recommend subagents?", "help me understand why running a DAG failed": advice or diagnosis, no order.
_ASKED_TARGET = (
    r"(?:(?:using|running|calling|spawning|launching)\s+)?"
    rf"(?:(?:a|an|the|my|that|these)\s+)?{_ANY_TARGET}\b"
)
_DIAGNOSIS_STOP = (
    r"(?:use|run|call|invoke|start|execute|spawn|launch|delegate|dispatch|try|spin\s+up|kick\s+off|"
    rf"{_ANY_TARGET})\b"
)
_DIAGNOSIS = re.compile(
    rf"^(?:(?!{_DIAGNOSIS_STOP})\w+(?:[-'’]\w+)*,?\s+)*(?:why|whether|if)\s+{_ASKED_TARGET}",
    re.IGNORECASE,
)
_ADVICE = re.compile(r"^(?:recommend|suggest|advise|think|say|ever)\b", re.IGNORECASE)
_PREDICATE_AFTER = re.compile(
    r"^\s+(?:is|are|was|were|has|have|had|does|do|did|broke|broken|failed|failing|crashed|errored|"
    r"hung|timed\s+out|caused|created|introduced|triggered|made|makes|takes|took|seems|looks|"
    r"won['’]t|wouldn['’]t|doesn['’]t|didn['’]t|isn['’]t|aren['’]t|wasn['’]t|weren['’]t|can['’]t)\b",
    re.IGNORECASE,
)
_NEGATION_BREAK = re.compile(r"(?:,\s*|\b(?:and|but)\s+)", re.IGNORECASE)

_ACTION_VERB_INVOKE = re.compile(
    rf"\b(?:use|run|call|invoke|start|execute|"
    rf"launch|dispatch|spawn|spin\s+up|kick\s+off|try|switch\s+to|"
    rf"(?:try|start|keep|resume|continue)\s+(?:using|running|calling|invoking|executing|launching|dispatching|spawning)|"
    rf"(?:do|handle)\s+(?:this|it|that)\s+(?:with|as|via|using|in)|"
    rf"usa|usar|use\s+o|roda|rodar|chama|chamar|executa|executar)\s+"
    rf"(?:(?:this|it|that)\s+(?:with|as|via|using|in)\s+)?"
    rf"(?:(?:a|an|the)\s+)?(?:omh\s+)?{_ANY_TARGET}\b",
    re.IGNORECASE,
)
_PREP_INVOKE = re.compile(
    rf"\b(?:with|via|using|through|com|usando)\s+(?:(?:a|an|the)\s+)?(?:omh\s+)?"
    rf"(?:{_TOOL_OR_WF}|{_SUBAGENT}|(?:a|the)\s+dag\b)",
    re.IGNORECASE,
)
_FAULT_BEFORE_WITH = re.compile(
    r"\b(?:problem|issue|wrong|trouble|error|matter|bug|crash|failure)\s+$",
    re.IGNORECASE,
)
_DELEGATE_TO_SUBAGENT = re.compile(
    rf"\b(?:delegate|fan\s+out|hand\s+off|delega(?:r)?)\s+"
    rf"(?:(?:this|it|that|the\s+\w+|work|tasks?|isso)\s+)?(?:to|with|para|pra)\s+{_SUBAGENT}\b",
    re.IGNORECASE,
)
_CAUSATIVE_SUBAGENT = re.compile(
    rf"\b(?:have|let|get|ask)\s+{_SUBAGENT}\s+"
    rf"(?:to\s+)?(?!running\b|failed\b|failing\b|broken\b|broke\b|enabled\b|disabled\b|working\b|"
    rf"stuck\b|left\b|open\b|available\b|ready\b|here\b|there\b|in\b|on\b|for\b)[a-z]+\b",
    re.IGNORECASE,
)
_CAUSATIVE_LEAD = re.compile(
    r"(?:^|(?:,|and|but|then|please)\s+|\b(?:can|could|would|will|shall)\s+(?:you|we)\s+(?:please\s+)?)$",
    re.IGNORECASE,
)
_TARGET_FOR_THIS = re.compile(
    rf"\b(?:{_TOOL_OR_WF}|{_SUBAGENT})\s+(?:for\s+this|on\s+this|here|in\s+(?:this\s+)?chat|nisso|aqui)\b|"
    rf"\bin[- ]chat\s+(?:{_TOOL_OR_WF}|sub[- ]?agents?|dag)\b|"
    rf"\bas\s+(?:a\s+)?(?:dag|dag[-_ ]?ulw|ulw(?:\s+workflow)?)\b",
    re.IGNORECASE,
)
_LEADING_TOOL = re.compile(
    r"^\s*(?:please\s+)?(?:delegate_task|omh_dag)\b(?!\s*(?:\?|$|(?:is|are|was|were|does|do|did|failed|broke|error|bug)\b))",
    re.IGNORECASE,
)

# A later "don't use subagents" takes the order back.
_RETRACTED = re.compile(
    r"\b(?:don['’]?t|do\s+not|never|no|não)\s+(?:(?:use|run|spawn|call|launch|start|usar?|rode)\s+)?(?:any\s+)?"
    rf"(?:{_TOOL_OR_WF}|sub[- ]?agents?)\b(?!\s+(?:to|on|for)\b)",
    re.IGNORECASE,
)

# Continuation cues for an ALREADY-OPEN in-chat run. The cue is the whole message:
# "continue writing the README elsewhere" is new work, and new work goes to the board.
_REFERENT = (
    r"(?:\s*,?\s*(?:please|then|now|with|on|it|this|that|there|anyway|dag|run|status|"
    r"the\s+(?:dag|run|nodes?|work|rest|same|sub[- ]?agents?)))*\s*[.!]*\s*$"
)
_CONTINUE_OPEN = re.compile(
    r"^\s*(?:please\s+)?(?:continue|keep\s+going|resume|proceed|go\s+ahead|settle|repair|"
    r"(?:cancel|stop)\s+the\s+(?:dag|run|sub[- ]?agents?)|(?:check\s+)?(?:the\s+)?(?:dag|run)\s+status|"
    r"continua|retoma|segue)" + _REFERENT,
    re.IGNORECASE,
)
# The answer to the chat's own question (a warning before an edit).
_AWAITING_REPLY = re.compile(
    r"^\s*(?:please\s+)?(?:yes|yeah|yep|yup|ok|okay|sure|go\s+ahead(?:\s+and\s+edit)?|go\s+for\s+it|proceed|continue|"
    r"keep\s+going|resume|do\s+it|edit(?:\s+(?:it|there))?\s+anyway|ignore\s+the\s+card|"
    r"sim|pode(?:\s+ir|\s+editar)?|vai|manda\s+ver|segue|continua|edita(?:\s+mesmo\s+assim)?)"
    r"(?:\s*[,.!]|" + _REFERENT + ")",
    re.IGNORECASE,
)

# Only a whole-message yes approves an edit beside a running card; "ok, but not there" does not.
_YES = (
    r"(?:yes|yeah|yep|yup|ok|okay|sure|go\s+ahead|go\s+for\s+it|proceed|continue|keep\s+going|resume|do\s+it|"
    r"edit(?:\s+(?:it|there))?(?:\s+anyway)?|ignore\s+the\s+card|sim|pode|vai|manda\s+ver|segue|continua|"
    r"edita(?:\s+mesmo\s+assim)?)\b"
)
_APPROVAL = re.compile(
    rf"^\s*(?:please\b[\s,]*)?{_YES}(?:[\s,.!]*(?:{_YES}|please\b|anyway\b|and\s+edit\b|ir\b|editar\b|mesmo\s+assim\b))*[\s,.!]*$",
    re.IGNORECASE,
)

_DELEG_COMPLETE = re.compile(
    r"\[ASYNC DELEGATION(?: BATCH)? COMPLETE\s+[—–-]\s+([^\],]+)\]"
)
_DELEG_TASK_FAILED = re.compile(
    r"\[ASYNC DELEGATION TASK FAILED\s+[—–-]\s+([^\],]+)[^\]]*\]"
)
_FOLLOWUP_END = "Stay within existing scope and approvals. Stop for any required decision."
_DAG_FINISHED = dag_run.FINISHED_STATES | frozenset({"completed", "failed"})


def is_followup(words: str) -> bool:
    """Whether this is the OMH TUI's own prompt to go on with a DAG (`dag_open_run_nudge.dag_followup`): no person wrote it."""
    return words.rstrip().endswith(_FOLLOWUP_END)


def followup_run(words: str, ran: set[str]) -> bool:
    """Whether such a prompt names a DAG that this chat's run still has open."""
    return is_followup(words) and any(re.search(rf"(?<![\w-]){re.escape(run)}(?![\w-])", words) for run in ran)


def child_allowed(name: str) -> bool:
    """Whether ``name`` may run on a child-result turn of an unlocked in-chat run."""
    return name in _CHILD_EXACT or bool(IN_CHAT_WORK.fullmatch(name))


def _executable(words: str) -> str:
    if not words:
        return ""
    unwrapped = _INLINE_TOKEN.sub(r"\1", words)
    return executable_routing_text(unwrapped)


def _clause_for_in_chat(clause: str, original_has_qmark: bool) -> tuple[str, bool]:
    """Return searchable text for an in-chat order check, stripping diagnosis leads instead of hiding trailing orders."""
    stripped = clause.strip()
    if not stripped:
        return "", False
    if polite := _POLITE_REQUEST.match(stripped):  # "can you explain how …" asks; "can you use …" orders
        stripped = re.sub(r"^please\s+", "", stripped[polite.end():].lstrip(), flags=re.IGNORECASE)
        if original_has_qmark and _OR_NOT.search(stripped):
            return "", False
        if not re.match(r"do\b", stripped, re.IGNORECASE) and (
            _ABOUT_QUESTION.search(stripped) or _ADVICE.search(stripped)
        ):
            return "", False
        if diag := _DIAGNOSIS.search(stripped):
            return stripped[diag.end():].strip(), True
        return clause, False
    if original_has_qmark or _ABOUT_QUESTION.search(stripped):
        return "", False
    if diag := _DIAGNOSIS.search(stripped):
        return stripped[diag.end():].strip(), True
    return clause, False


def _clause_is_question(clause: str, original_has_qmark: bool) -> bool:
    body, from_diag = _clause_for_in_chat(clause, original_has_qmark)
    return not body or from_diag


def _negated(before: str, *, reset_on_coord: bool = False) -> bool:
    cleaned = _INTERJECTION.sub("", before)
    if reset_on_coord:
        parts = _NEGATION_BREAK.split(cleaned)
        if len(parts) > 1 and all(
            _NEGATION_BEFORE.sub("", part).strip() for part in parts[:-1] if _NEGATION_BEFORE.search(part)
        ):
            cleaned = parts[-1]
    return bool(_NEGATION_BEFORE.search(cleaned))


def wants_board(words: str) -> bool:
    """Whether the person's message explicitly asks to send/move work to the Kanban board."""
    text = _executable(words)
    if not text.strip():
        return False
    for raw_clause in re.split(r"(?:\r?\n|[.;!])+", text):
        if not raw_clause.strip():
            continue
        has_q = "?" in raw_clause or "？" in raw_clause
        for part in re.split(r"[?？]+", raw_clause):
            clause = part.strip()
            if not clause:
                continue
            if _clause_is_question(clause, has_q):
                continue
            for match in _BOARD_REQUEST.finditer(clause):
                if not _negated(clause[:match.start()], reset_on_coord=True):
                    return True
    return False


def _sigil_unlocks(text: str) -> bool:
    match = _SIGIL_LEAD.match(text)
    if not match:
        return False
    tail = text[match.end():].strip()
    if not tail:
        return True
    first = tail.split(maxsplit=1)[0].casefold()
    if first in _SIGIL_CONTROL or _SIGIL_DECLINE.match(tail):
        return False
    has_q = tail.endswith(("?", "？"))
    return not _clause_is_question(tail, has_q)


def wants_in_chat(words: str) -> bool:
    """Whether the person's own message explicitly asks for delegate_task, omh_dag, dag/ulw, or subagents."""
    if not words or not words.strip() or wants_board(words):
        return False
    text = _executable(words)
    if not text.strip() or _RETRACTED.search(text):
        return False
    routed = workflow_commands.workflow_routing_text(text)
    if dag_ulw_cues.invokes_dag_ulw(routed):
        return True
    if workflow_commands.expand_workflow_command(text) != text:
        return True
    if workflow_commands.messenger_workflow(text) is not None:
        return True
    if _sigil_unlocks(text):
        return True
    for raw_clause in re.split(r"(?:\r?\n|[.;!])+", text):
        if not raw_clause.strip():
            continue
        for sub in re.finditer(r"[^?？]+[?？]?", raw_clause):
            chunk = sub.group(0).strip()
            if not chunk:
                continue
            has_q = chunk.endswith(("?", "？"))
            clause = chunk.rstrip("?？").strip()
            body, from_diag = _clause_for_in_chat(clause, has_q)
            if not body:
                continue
            for pattern, check_fault, reset_coord in (
                (_ACTION_VERB_INVOKE, False, True),
                (_PREP_INVOKE, True, False),
                (_DELEGATE_TO_SUBAGENT, False, True),
                (_CAUSATIVE_SUBAGENT, False, True),
                (_TARGET_FOR_THIS, False, False),
                (_LEADING_TOOL, False, False),
            ):
                for match in pattern.finditer(body):
                    before, after = body[:match.start()], body[match.end():]
                    if pattern is _CAUSATIVE_SUBAGENT and not _CAUSATIVE_LEAD.search(before):
                        continue
                    if _negated(before, reset_on_coord=reset_coord) or _REPORTED.search(body[:match.end()]) or (
                        pattern in (_ACTION_VERB_INVOKE, _PREP_INVOKE) and _DESCRIBED.search(before)
                    ):
                        continue
                    matched_low = match.group(0).lower()
                    if (
                        pattern is _PREP_INVOKE
                        and matched_low.startswith(("using", "usando"))
                        and not before.strip()
                        and not after.lstrip().startswith(",")
                    ):
                        continue
                    if (from_diag or pattern in (_PREP_INVOKE, _TARGET_FOR_THIS)) and _PREDICATE_AFTER.match(after):
                        continue
                    if check_fault and matched_low.startswith("with") and _FAULT_BEFORE_WITH.search(before):
                        continue
                    return True
    return False


def continues_run(words: str, *, awaiting_reply: bool = False) -> bool:
    """Whether a person's follow-up continues an already-open in-chat run rather than starting unrelated work."""
    if not words or not words.strip() or wants_board(words):
        return False
    if wants_in_chat(words):
        return True
    text = _executable(words).strip()
    if not text:
        return False
    if awaiting_reply and _AWAITING_REPLY.match(text):
        return True
    return bool(_CONTINUE_OPEN.match(text))


def approves(words: str) -> bool:
    """Whether the whole message is a yes to the warning the chat just gave."""
    return bool(_APPROVAL.match(_executable(words or "").strip()))


def parse_delivered_delegations(message: str) -> set[str]:
    """Extract delegation IDs carried by a Hermes async delegation completion notice."""
    if not isinstance(message, str) or not message:
        return set()
    found = [*_DELEG_COMPLETE.finditer(message), *_DELEG_TASK_FAILED.finditer(message)]
    return {m.group(1).strip() for m in found if m.group(1).strip()}


def parse_completed_delegations(message: str) -> set[str]:
    """The IDs whose results this notice carries; one batched turn can also hold failure warnings."""
    if not isinstance(message, str) or not message:
        return set()
    return {m.group(1).strip() for m in _DELEG_COMPLETE.finditer(message) if m.group(1).strip()}


def is_task_failure_notice(message: str) -> bool:
    """True when the notice is an early single-task failure warning while a fan-out batch still runs."""
    return isinstance(message, str) and bool(_DELEG_TASK_FAILED.search(message))


def parse_delegate_dispatch(result: str) -> tuple[set[str], int]:
    """Return ``(delegation_ids, unnamed_count)`` for a background `delegate_task` result."""
    try:
        payload = json.loads(result)
    except (TypeError, ValueError, RecursionError):
        return set(), 0
    if not isinstance(payload, dict):
        return set(), 0
    status = str(payload.get("status") or "").strip().lower()
    mode = str(payload.get("mode") or "").strip().lower()
    if status not in ("dispatched", "running", "background") and mode != "background":
        return set(), 0
    ids: set[str] = set()
    units = payload.get("units")
    if isinstance(units, list):
        for unit in units:
            if isinstance(unit, dict):
                uid = str(unit.get("delegation_id") or "").strip()
                if uid:
                    ids.add(uid)
    if not ids:
        did = str(payload.get("delegation_id") or "").strip()
        if did:
            ids.add(did)
    return (ids, 0) if ids else (set(), 1)


def parse_dag_result(result: str) -> tuple[str, bool] | None:
    """Return ``(run_id, is_finished)`` for an `omh_dag` tool result, or None."""
    try:
        payload = json.loads(result)
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(payload, dict) or payload.get("status") != "ok":
        return None
    run_id = str(payload.get("run") or "").strip()
    state = str(payload.get("state") or "").strip().lower()
    if not run_id or not state:
        return None
    reasons = payload.get("verdict_reasons")
    unverified = payload.get("verdict") in ("unverified", "inconclusive") and reasons != ["no_producers"]
    return run_id, state in _DAG_FINISHED and not (state == "done" and unverified)


def owed_children(session_key: str, session_id: str) -> int:
    """Best-effort live count of async child delegations still owed to this session."""
    if not session_key and not session_id:
        return 0
    try:
        from agent.subagents import background
    except ImportError:
        return 0
    try:
        return int(
            background.owed_result_count(
                session_key=session_key or "",
                origin_ui_session_id=session_id or "",
                parent_session_id=session_id or "",
            )
        )
    except (OSError, ValueError, TypeError, sqlite3.Error, AttributeError):
        return 0


def dag_finished_on_disk(home: Path, session_id: str, run_id: str) -> bool:
    """Return True if a DAG run file exists on disk and its status/cancel mark is already finished."""
    if not session_id or not run_id:
        return False
    try:
        omh_home = runtime_paths.plugin_home()
        path = dag_run.record_path(omh_home, session_id, run_id)
        record = dag_run.read_run(path)
    except (OSError, ValueError, TypeError, RuntimeError):
        return False
    if not isinstance(record, dict):
        return False
    if record.get("cancelled_at") is not None:
        return True
    try:
        derived = dag_run.derive(record, (), time.time())
        state = dag_run.run_state(record, derived)
        if state == "done":  # the same test `dag_followup` uses before it asks for the missing verification
            verdict, reasons = dag_run.goal_verdict(record, derived)
            return (verdict not in ("unverified", "inconclusive") or reasons == ["no_producers"]
                    or not dag_run.extend_rounds_left(record) or len(record["nodes"]) >= dag_run.MAX_NODES)
    except (KeyError, TypeError, ValueError):
        state = str(record.get("state") or "").strip().lower()
    return state in _DAG_FINISHED


def running_cards_in_project(
    home: Path,
    project: Path | None,
    targets: Sequence[Path] = (),
) -> list[tuple[str, str]]:
    """Return ``[(task_id, title), ...]`` for running Kanban cards working in ``project`` or holding one of ``targets``.

    ``project`` is None outside a git repository: a card's folder still counts when a target is inside it."""
    try:
        proj = project.expanduser().resolve() if project else None
    except OSError:
        proj = project
    resolved_targets: list[Path] = []
    for target in targets:
        try:
            resolved_targets.append(target.expanduser().resolve())
        except OSError:
            resolved_targets.append(target)

    found: dict[str, str] = {}
    query = (
        "SELECT id, title, workspace_kind, workspace_path "
        "FROM tasks WHERE status = 'running' AND COALESCE(workspace_path, '') != '' ORDER BY id"
    )
    for board in kanban_board_reader.board_slugs(home):
        path = kanban_board_reader.kanban_db_path(home, board)
        if not path:
            continue
        try:
            with closing(connect_readonly(path, timeout=1.0)) as db:
                db.row_factory = sqlite3.Row
                for row in db.execute(query):
                    raw_ws = str(row["workspace_path"] or "").strip()
                    if not raw_ws:
                        continue
                    try:
                        ws = Path(raw_ws).expanduser().resolve()
                    except OSError:
                        continue
                    kind = str(row["workspace_kind"] or "").strip().lower()
                    same = (
                        ws == proj
                        or any(t == ws or t.is_relative_to(ws) for t in resolved_targets)
                        or (proj is not None and kind != "worktree" and (ws.is_relative_to(proj) or proj.is_relative_to(ws)))
                    )
                    if same:
                        found.setdefault(str(row["id"]), str(row["title"] or "").strip())
        except (OSError, sqlite3.Error, ValueError):
            continue
    return list(found.items())


def format_card_list(cards: Sequence[tuple[str, str]]) -> str:
    return ", ".join(f'{cid} "{title}"' if title else cid for cid, title in cards)