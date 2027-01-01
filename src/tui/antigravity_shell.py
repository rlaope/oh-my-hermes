"""Presentation and key policy for the borrowed OMH terminal. No ACP requests."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import TYPE_CHECKING

from .agent_runtime import LIVE_PAGES
from .markdown import clean_text
from .style import Line, Span
from .theme import Theme
from .width import truncate_line

if TYPE_CHECKING:
    from pathlib import Path
    from .composer import Composer

ALIASES = {'/cost': '/usage', '/reasoning': '/effort', '/q': '/queue', '/s': '/steer', '/ts': '/timestamps'}
SHORTCUTS = (
    'Tab commands and @files · Ctrl+G model · Ctrl+T effort · Alt+M native plan mode',
    'Ctrl+P fold plan · Ctrl+S Places · Ctrl+R history · Ctrl+L redraw · Esc Esc recall',
    'Ctrl+O details · Ctrl+V paste · Alt+I attachments · Alt+P local proofreading · ? commands',
    '↑ edit queued text · Alt+↓/↑ rotate queue · /queue or /q · /s steer · /ts timestamps',
    'Mouse: select rows, wheel scrolls · Enter confirms · Shift-drag for terminal selection',
    'Esc stop or go back · Ctrl+C cancel turn · /hermes return · Alt+G switch with draft · Ctrl+D leave',
)


def attachments(editor: Composer) -> list[str]:
    """Preview the snapshot only; no path reads, binary rendering or re-encoding."""
    from .antigravity_media import Attachment

    lines = ['Unsent snapshots · Esc to go back and edit']
    for token in editor.text:
        if token not in editor.images:
            continue
        label, item = editor.images[token]
        lines.append(f'{clean_text(label)} · {item.mime} · {len(item.data)} bytes')
        if isinstance(item, Attachment) and item.kind == 'resource':
            lines.append('Includes URI: ' + clean_text(item.uri))
            if not item.mime.startswith(('application/pdf', 'video/')):
                lines.append('Text excerpt: ' + clean_text(item.data[:600].decode('utf-8', 'replace')))
        if len(lines) > 24:
            break
    return lines if len(lines) > 1 else ['No attachments in the editor.']


def split(text: str) -> tuple[str, str]:
    parts = text.strip().split(maxsplit=1)
    name = parts[0] if parts else ''
    return ALIASES.get(name, name), parts[1] if len(parts) == 2 else ''


def while_working(name: str, arg: str) -> bool:
    """Opt in exact local forms, not whole command families with mutating subcommands."""
    if name in ('/history', '/diff', '/copy'):
        return True
    if name == '/usage':
        return arg == 'local'
    if name == '/sync':
        return arg in ('pause', 'off')
    if name.startswith('/') and name[1:] in LIVE_PAGES:
        return not arg or arg.split()[:1] == ['live']
    return not arg and name in ('/status', '/help', '/keys', '/todos', '/activity', '/capabilities', '/recover')


def plan_lines(plan: list[str], folded: bool, width: int, height: int, theme: Theme) -> list[Line]:
    if not plan or height < 6:
        return []
    done = sum(row.startswith('[completed] ') for row in plan)
    room = min(5, max(0, height // 3 - 2))
    hint = ' · Ctrl+P ' + ('expand' if folded else 'fold') if room else ''
    result = [(Span(f'  Plan {done}/{len(plan)}{hint}', theme.ok if done == len(plan) else theme.brand),)]
    if not folded and room:
        current = next((i for i, row in enumerate(plan) if row.startswith('[in progress] ')), None)
        if current is None:
            current = next((i for i, row in enumerate(plan) if row.startswith('[pending] ')), len(plan) - 1)
        top = max(0, min(current - 1, len(plan) - room))
        for index, step in enumerate(plan[top:top + room], top + 1):
            status, _, text = step.partition('] ')
            mark, style = {'[completed': ('✓', theme.ok), '[in progress': ('›', theme.running)}.get(status, ('·', theme.muted))
            result.append((Span(f'  {mark} {index}. ', style), Span(clean_text(text or step), style)))
    return [truncate_line(line, width) for line in result]


@dataclass
class Suggestions:
    """Names only. Don't walk the tree on every streaming paint or open the suggested file."""
    previous: tuple = ()
    labels: tuple[str, ...] = ()

    def lines(self, editor: Composer, commands: list[tuple[str, str]], roots: tuple[Path, ...],
              files: bool, width: int, theme: Theme) -> list[Line]:
        if editor.pastes or editor.images or editor.normal:
            return []
        text = editor.text[:editor.caret]
        labels = []
        if text.startswith('/') and editor.caret == len(editor.text) and not any(c.isspace() for c in text):
            labels = [label for label, command in commands if command.startswith(text) and command.strip() != text][:3]
        elif files and (match := re.search(r'(?<!\S)@([^\s@]{1,160})$', text)):
            from .antigravity_media import candidates

            key = (roots, match[1])
            if self.previous != key:
                self.previous = key
                try:
                    self.labels = tuple(label for label, _ in candidates(roots, match[1])[:3])
                except (OSError, ValueError):
                    self.labels = ()
            labels = list(self.labels)
        return [truncate_line((Span('  Tab  ' if i == 0 else '       ', theme.hint),
                               Span(clean_text(label), theme.menu)), width) for i, label in enumerate(labels)]
