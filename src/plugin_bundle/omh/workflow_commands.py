"""Explicit workflow shortcuts shared by the clients, gateway and routing readers.

A common word in a sentence is never a command. Only the opening marker
changes. Hermes still loads the existing skill with its normal access checks.
"""
from __future__ import annotations

import re

from .dag_ulw_cues import invokes_dag_ulw
from .invocation_cues import invoked_instruction
from .name_report_cues import about_the_skill, asks_for_something

_HEAD = re.compile(r"^[ \t]*(?P<command>/(?:dag|agents)|(?:dag|agents):)(?=[ \t]+\S)", re.I | re.ASCII)
_ROUTING_MARKER = re.compile(r"^[ \t]*(?:/(?:dag|agents|persistent)|(?:dag|agents):)(?=\s|$)", re.I)
_PERSISTENT_TASK = re.compile(r"^[ \t]*/persistent[ \t]+start[ \t]+(?=\S)", re.I)
_NON_TASK = re.compile(
    r"(?:(?:session[_-])?[0-9a-f][0-9a-f_-]{6,}|[0-9]+|[0-9]{8}_[0-9]{6}_[a-z0-9]+"
    r"|(?:실행\s*)?(?:현황|상태|결과|진행률|진행\s*(?:상황|상태))(?:을|를)?(?:\s*(?:알려|보여)\s*(?:줘|주세요))?[.!?]?"
    r"|(?:사용법|설명해\s*(?:줘|주세요)|중지|도움말))", re.I,
)
_DECLINE = re.compile(r"^(?:(?:please[ \t]+)?(?:no|not|don['’]t|do not|never)\b|말고|쓰지 마|하지 마|사용하지 마)", re.I)
_CONTROL = frozenset({
    "status", "pause", "resume", "stop", "cancel", "history", "help", "?", "list", "ls", "logs", "steer", "interrupt",
})


# Lexical hints shared with the composer. They never authorize a gateway action.
WORK_ACTION = re.compile(
    r"^(?:please\s+)?(?:review|test|fix|implement|build|create|verify|run|check|investigate|repair|"
    r"update|migrate|audit|ship|refactor|debug|write|research|compare|split|find|make|analyze|"
    r"analyse|resolve|finish|complete|add|remove)\s+(?!(?:the|a|an|my|our|all)$)\S+", re.I,
)
NON_WORK = re.compile(
    r"^(?:(?:please|pls|plz|start|a|an|the)[.!]?$|"
    r"(?:(?:can|could|would) you )?(?:please )?(?:help|status|list|stop|pause|resume|cancel|history|logs|"
    r"example|usage|vs\.?|explain|tell me about|tell me how|(?:see|show|check|run) (?:the )?status)\b|"
    r"(?:run|work) in (?:parallel|the background)[.!]?$|(?:사용법|설명|알려줘|상태|진행 상황|언제까지|안녕))"
    r"|\b(?:please\s+)?(?:do not|don['’]t|never)\s+(?:start|run|execute|proceed|begin|launch)\b"
    r"|\bnot (?:now|yet)[.!]?$|(?:설명\s*(?:좀\s*)?해|알려)\s*(?:줘|주세요)[.!]*$"
    r"|(?:하지|쓰지)\s*(?:마|말)|말고|하면 안 돼", re.I,
)


_CHAT_HEAD = re.compile(r"^[ \t]*(?P<marker>/(?:dag|agents)|(?:dag|agents):?)(?=[ \t]+\S)", re.I | re.ASCII)
_DESCRIPTION = re.compile(r"\b(?:by default|automatically|every (?:day|week|time))\b[.!]?$", re.I)


def messenger_workflow_candidate(text: object) -> bool:
    """Cheap prefilter before asking the host to preserve the caller's context."""
    return isinstance(text, str) and _CHAT_HEAD.match(text) is not None


def messenger_workflow(text: str) -> tuple[str, str] | None:
    """Interpret a direct chat task. The original event still has to pass host admission."""
    match = _CHAT_HEAD.match(text)
    if not match:
        return None
    marker = match["marker"].lower()
    task = text[match.end():].strip()
    alias = marker.strip("/:")
    if NON_WORK.search(task) or task.endswith(("?", "？")):
        return None
    if not marker.startswith("/"):
        # A bare noun can be the subject of a report. Require a request with
        # an object or a recognized Korean request ending. Never turn a pasted
        # conversation or command list into a single instruction.
        if len(text.splitlines()) != 1 or _DESCRIPTION.search(task):
            return None
        if marker == alias and not (WORK_ACTION.match(task) or (
            re.search(r"[가-힣][.!~]*$", task) and asks_for_something(task)
        )):
            return None
    canonical = "/" + alias + text[match.end():]
    expanded = expand_workflow_command(canonical)
    return (alias, expanded) if expanded != canonical else None


def declines_workflow(task: str) -> bool:
    """A negative request after a shortcut grants no workflow."""
    return bool(_DECLINE.match(task))


def expand_workflow_command(text: str) -> str:
    """Resolve a task-bearing command, leaving queries, controls and arguments intact."""
    match = _HEAD.match(text)
    if not match:
        return text
    tail = text[match.end():]
    task = tail.strip()
    if not task:
        return text
    first = task.split(maxsplit=1)[0].casefold()
    if first in _CONTROL or _NON_TASK.fullmatch(task) or declines_workflow(task):
        return text
    if task.startswith(("-", ">", "`", '"', "'", "“", "‘", "「", "/", "?", "？")):
        return text
    dag = match["command"].strip("/:").casefold() == "dag"
    command = "/dag-ulw" if dag else "/ulw-work"
    if dag:
        if not invokes_dag_ulw(command + tail):
            return text
    elif invoked_instruction("ultrawork", task) or about_the_skill("ultrawork", task):
        return text
    return text[:match.start("command")] + command + tail


DELEGATED_CONTEXT_PREFIX = "CONTEXT:\n"
DELEGATED_TASK_DELIMITER = "\n\nTASK:\n"


def delegated_task_text(text: str) -> str:
    """Return the task body after Hermes's `CONTEXT:\\n...\\n\\nTASK:\\n` brief prefix.

    Shared by routing (`workflow_routing_text`) and opener extraction (`delegation_graph`)
    so both split on the LAST `\\n\\nTASK:\\n` delimiter when a shared brief quotes an
    example `TASK:` block.
    """
    if text.startswith(DELEGATED_CONTEXT_PREFIX):
        _, sep, tail = text.rpartition(DELEGATED_TASK_DELIMITER)
        if sep:
            return tail
    return text


def workflow_routing_text(text: str) -> str:
    """Project a direct invocation for workflow matching only. Never submit this as user input.

    A local or gateway controller alone can grant a Persistent start. A route
    may offer the goal planner, never start a loop for a lookup or grant a
    background task. A reserved control closes matching for this message.
    """
    # Hermes child_task_message puts the cacheable sibling brief first. Its
    # CONTEXT: header is not an invocation of the terminology workflow.
    text = delegated_task_text(text)
    if not _ROUTING_MARKER.match(text):
        return text
    start = _PERSISTENT_TASK.match(text)
    if start:
        task = text[start.end():].strip()
        if task and not declines_workflow(task) and not invoked_instruction("loop", task):
            return "/ulw-loop " + task
        return ""
    expanded = expand_workflow_command(text)
    return expanded if expanded != text else ""
