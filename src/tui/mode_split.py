"""Two modes typed in one message: `/dag <task>` and `/persistent start <goal>`, in either order.

One message starts one workflow, so the second command used to travel on as
words of the first one's task. This only finds the two parts. The terminal
asks before it starts either (`PersistentMode._ask_split`): the second marker
may be a word of the task ("document /persistent start ...").
"""

from __future__ import annotations

import re
from typing import NamedTuple

from ..plugin_bundle.omh import persistent_input
from ..plugin_bundle.omh.invocation_cues import invoked_instruction
from ..plugin_bundle.omh.name_report_cues import asks_after_the_name, reports_on_the_name
from ..plugin_bundle.omh.workflow_commands import NON_WORK, declines_workflow, expand_workflow_command

_MARKER = re.compile(r"(?<!\S)(?:/dag|/persistent[ \t]+(?:start|background))(?=[ \t]+\S)", re.I | re.ASCII)
_JOINS = frozenset({"and", "then", "also", "그리고"})  # words between the two commands that belong to neither task


class ModeSplit(NamedTuple):
    dag: str  # the whole `/dag <task>` command
    goal: str  # the Persistent objective alone
    dag_range: tuple[int, int]  # each command's marker in the text
    persistent_range: tuple[int, int]


def is_objective(task: str) -> bool:
    """Keep lookups, quoted examples, controls and negative requests from counting as a new task."""
    return bool(task and task[0] not in "/!>`'\"“‘「-?？" and not task.endswith(("?", "？"))
                and not NON_WORK.search(task) and not declines_workflow(task)
                and not invoked_instruction("loop", task)
                and not asks_after_the_name(task, about_anything=True) and not reports_on_the_name(task))


def _unjoined(part: str) -> str:
    """`part` without the separators and joining words at its end. It runs on every edit, so each step only shortens."""
    while True:
        part = part.rstrip(" \t\r\n,;")
        head, *word = part.rsplit(maxsplit=1)[:2] or [""]
        if not word or word[0].casefold() not in _JOINS:
            return part
        part = head


def split_modes(text: str) -> ModeSplit | None:
    """The two commands in `text`, or None unless it opens with one and holds exactly one of each, both with work."""
    marks = list(_MARKER.finditer(text))
    if len(marks) != 2 or text[:marks[0].start()].strip():
        return None
    first, second = marks
    before = text[:second.start()]
    if (any(before.count(quote) % 2 for quote in ('"', "`", "~~~"))
            or before.count("“") > before.count("”") or before.rpartition("\n")[2].lstrip().startswith(">")):
        return None  # the second one sits inside a quotation or code
    dag = goal = None
    for mark, part in ((first, text[first.start():second.start()]), (second, text[second.start():])):
        part = _unjoined(part)
        if mark[0].casefold() == "/dag":
            if expand_workflow_command(part) != part and is_objective(part[len(mark[0]):].strip()):
                dag = part, mark.span()
        else:
            control = persistent_input.parse(part)
            if control is not None and control[0] in ("start", "background") and is_objective(control[1]):
                goal = control[1], mark.span()
    if dag is None or goal is None:
        return None
    return ModeSplit(dag[0], goal[0], dag[1], goal[1])
