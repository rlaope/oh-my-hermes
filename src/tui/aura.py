"""Workflow colour for the draft, live worker titles and Persistent status.

A preview never submits or rewrites a prompt. Independent work gets parallel
cyan glints. A Persistent objective gets a mint band that goes around both
rules. The legacy violet DAG marker keeps its wider token grammar.

A task starting with `/dag` or `DAG:` lights up its opening marker the same way.
While the draft holds `dag-ulw`, `dag ulw` or `/dag-ulw` (any case, a whole
token, though a Korean particle may follow it: `dag-ulwx`, `undag ulw` and
a path's `src/dag-ulw/` are none), the
token's letters run violet, magenta, pink and lavender (`Theme.aura`) with a
near-white band sweeping through them (`Theme.aura_glint`), and the
composer's two rules are drawn heavy (`AURA_RULE`) in the same gradient with
a band of their own travelling along them. Nothing else moves: the rows, the
caret and the cells are the draft's own.

It moves only at the truecolor depth with motion on, and only while the
token is there, so the app ticks for it then and never otherwise
(`App._aura_live`). At 256 or 16 colours it stands still; at the `NO_COLOR`
depth, and on a background where its band would not show
(`theme.aura_moves`), the token and the heavy rules are bold and still.

The same aura marks a dag-ulw node that runs, where it is drawn live: its
title in the agent tree under the composer (`dag_tree`) and its box's border
and title in `/dag` (`panels.dag_page_lines`), stepped across the title or
the box with the band moving through (`aura_text`). It moves under the same
conditions (`App._aura_moves`), and where it would not move those draw as
they always have: a still aura is not drawn there, and the graph printed into
the transcript is never live.
"""

from __future__ import annotations

from collections.abc import Sequence
import re
from typing import NamedTuple

from ..plugin_bundle.omh import persistent_input
from ..plugin_bundle.omh.invocation_cues import invoked_instruction
from ..plugin_bundle.omh.name_report_cues import asks_after_the_name, asks_for_something, reports_on_the_name
from ..plugin_bundle.omh.workflow_commands import declines_workflow, expand_workflow_command
from .style import Line, Span, Style
from .width import clusters_as_written

AURA_RULE = "━"  # the composer's rules while the aura is on: heavy, the cells of `frame.RULE`
GLINT_CELLS = 2  # the band through the token
RULE_GLINT_CELLS = 16  # the band along a rule
RULE_GLINT_SPEED = 4  # cells the rule's band travels a phase

# A whole `dag-ulw`, `dag ulw` or `/dag-ulw` token: nothing a word or a path goes on with on either side. It ends on an
# ASCII class, so a Korean particle (`dag-ulw로`, `/dag-ulw를`) leaves it whole, as the router reads it.
_KEYWORD = re.compile(r"(?<![\w./-])/?dag[- ]ulw(?![A-Za-z0-9_/-])", re.IGNORECASE)


def aura_ranges(text: str) -> list[tuple[int, int]]:
    """Paint the command marker, never a bare graph viewer, status request or ordinary mention."""
    ranges = [match.span() for match in _KEYWORD.finditer(text)]
    draft = text.lstrip(" \t")
    if draft[:4].lower() in ("/dag", "dag:"):
        start = len(text) - len(draft)
        if (not ranges or ranges[0][0] != start) and expand_workflow_command(text) != text:
            ranges.insert(0, (start, start + 4))
    return ranges


class DraftAura(NamedTuple):
    kind: str = ""
    ranges: tuple[tuple[int, int], ...] = ()


PLAIN = DraftAura()
_AGENTS = re.compile(r"(?:/agents|agents:|agents|/ulw-work|ulw[- ]work)(?=[ \t]+\S)", re.I | re.ASCII)
_PERSISTENT = re.compile(r"(?:/?persistent|/ulw-loop)(?:[ \t]+(?:start|background))?(?=[ \t]+\S)", re.I | re.ASCII)
# Bare "agents" can be an English subject. Require a direct request with an object,
# in addition to the exclusions used by the task shortcut. This is a display hint only.
_ACTION = re.compile(
    r"^(?:please\s+)?(?:review|test|fix|implement|build|create|verify|run|check|investigate|repair|"
    r"update|migrate|audit|ship|refactor|debug|write|research|compare|split|find|make|analyze|"
    r"analyse|resolve|finish|complete|add|remove)\s+(?!(?:the|a|an|my|our|all)$)\S+", re.I,
)


# Only the presentation layer uses these exclusions. Parsed controls and
# outbound prompts still belong to the controller and the existing router.
_NON_WORK = re.compile(
    r"^(?:(?:please|pls|plz|start|a|an|the)[.!]?$|"
    r"(?:(?:can|could|would) you )?(?:please )?(?:help|status|list|stop|pause|resume|cancel|history|logs|"
    r"example|usage|vs\.?|explain|tell me about|tell me how|(?:see|show|check|run) (?:the )?status)\b|"
    r"(?:run|work) in (?:parallel|the background)[.!]?$|(?:사용법|설명|알려줘|상태|진행 상황|언제까지|안녕))"
    r"|\b(?:please\s+)?(?:do not|don['’]t|never)\s+(?:start|run|execute|proceed|begin|launch)\b"
    r"|\bnot (?:now|yet)[.!]?$|(?:설명\s*(?:좀\s*)?해|알려)\s*(?:줘|주세요)[.!]*$"
    r"|(?:하지|쓰지)\s*(?:마|말)|말고|하면 안 돼", re.I,
)


def _objective(task: str) -> bool:
    """Keep lookups, quoted examples, controls and negative requests out of a new task preview."""
    return bool(task and task[0] not in "/!>`'\"“‘「-?？" and not task.endswith(("?", "？"))
                and not _NON_WORK.search(task) and not declines_workflow(task)
                and not invoked_instruction("loop", task)
                and not asks_after_the_name(task, about_anything=True) and not reports_on_the_name(task))


def draft_aura(text: str, *, policy: str = "explicit", armed: bool = False) -> DraftAura:
    """Classify a visible draft. The controllers still check the submitted input and live policy."""
    draft = text.lstrip(" \t")
    start = len(text) - len(draft)
    if not draft or draft[0] in "\r\n!":
        return PLAIN
    if armed or policy == "natural" or draft.startswith("/"):
        control = persistent_input.parse(draft, policy=policy)
        if control is not None:
            action, goal = control
            if action not in ("start", "background") or not goal:
                return PLAIN
            marker = _PERSISTENT.match(draft)
            # Unmarked imperatives already passed the full natural-mode grammar.
            # In particular, "don't stop until ..." is an affirmative request.
            if marker and not _objective(goal):
                return PLAIN
            end = marker.end() if marker else len(draft.split(maxsplit=1)[0])
            return DraftAura("persistent", ((start, start + end),))
        if armed and policy != "off" and not draft.startswith("/"):
            if not _objective(draft.strip()):
                return PLAIN
            return DraftAura("persistent", ((start, start + len(draft.split(maxsplit=1)[0])),))
    marker = _AGENTS.match(draft)
    if marker:
        task = draft[marker.end():].strip()
        shortcut = "Agents: " + task
        if _NON_WORK.search(task) or task.endswith(("?", "？")) or expand_workflow_command(shortcut) == shortcut:
            return PLAIN
        if marker[0].casefold() == "agents":
            if not (_ACTION.match(task) or asks_for_something(task)) or task.casefold().endswith(" by default"):
                return PLAIN
        return DraftAura("agents", ((start, start + marker.end()),))
    ranges = aura_ranges(text)
    return DraftAura("dag", tuple(ranges)) if ranges else PLAIN


def _step(at: int, span: int, steps: int) -> int:
    """The gradient step of cell `at` of `span`: the first cell the first step, the last the last."""
    return at * (steps - 1) // max(span - 1, 1)


def aura_style(base: Sequence[Style], glint: Sequence[Style], offset: int, span: int, phase: int) -> Style:
    """The style of the token's cell `offset` of `span` at `phase`: its step of the gradient, from the band's while the
    band, `GLINT_CELLS` wide and a cell a phase, passes over it (it enters from the left and leaves at the right)."""
    band = phase % (span + 2 * GLINT_CELLS) - GLINT_CELLS
    step = _step(offset, span, len(base))
    return glint[step] if band <= offset < band + GLINT_CELLS else base[step]


def aura_rule(width: int, base: Sequence[Style], glint: Sequence[Style], phase: int, *,
              kind: str = "dag", bottom: bool = False) -> Line:
    """A composer rule `width` cells of `AURA_RULE` in the gradient, a band `RULE_GLINT_CELLS` wide travelling along it
    `RULE_GLINT_SPEED` cells a phase."""
    if width <= 0 or not base:
        return ()
    band = (phase * RULE_GLINT_SPEED) % (width + RULE_GLINT_CELLS) - RULE_GLINT_CELLS
    if kind == "agents":
        # Separate beams advance together. Even a narrow terminal keeps some unlit cells.
        spacing = max(1, width // 3)
        band = (phase * RULE_GLINT_SPEED) % spacing
    elif kind == "persistent":
        # Traverse the upper rule left to right, returning right to left along the lower rule.
        band = phase * RULE_GLINT_SPEED % max(1, 2 * width)
    spans: list[Span] = []
    for at in range(width):
        step = _step(at, width, len(base))
        if kind == "agents":
            lit = (at - band) % spacing < min(RULE_GLINT_CELLS, max(1, spacing // 3))
        elif kind == "persistent":
            offset = 2 * width - 1 - at if bottom else at
            lit = (offset - band) % (2 * width) < min(RULE_GLINT_CELLS, max(1, width // 3))
        else:
            lit = band <= at < band + RULE_GLINT_CELLS
        style = glint[step] if lit else base[step]
        if spans and spans[-1].style == style:
            spans[-1] = Span(spans[-1].text + AURA_RULE, style)
        else:
            spans.append(Span(AURA_RULE, style))
    return tuple(spans)


def aura_text(text: str, base: Sequence[Style], glint: Sequence[Style], phase: int) -> list[Span]:
    """`text` a character at a time in the aura at `phase`: each its step of the gradient across `text`, and the band's
    where the band passes (`aura_style`)."""
    parts = clusters_as_written(text)
    return [Span(char, aura_style(base, glint, at, len(parts), phase)) for at, char in enumerate(parts)]
