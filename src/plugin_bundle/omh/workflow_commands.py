"""Explicit workflow shortcuts shared by the clients, gateway and routing readers.

A common word in a sentence is never a command. Only the opening marker
changes. Hermes still loads the existing skill with its normal access checks.
"""
from __future__ import annotations

import re

from .dag_ulw_cues import invokes_dag_ulw
from .invocation_cues import invoked_instruction
from .name_report_cues import about_the_skill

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


def workflow_routing_text(text: str) -> str:
    """Project a direct invocation for workflow matching only. Never submit this as user input.

    A local or gateway controller alone can grant a Persistent start. A route
    may offer the goal planner, never start a loop for a lookup or grant a
    background task. A reserved control closes matching for this message.
    """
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
