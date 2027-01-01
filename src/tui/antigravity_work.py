"""Visit-local readers and explicit edits of the *shared* board, never the Hermes dispatcher."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ..mcp.agent_work import Board, Record, safe
from .markdown import clean_text

if TYPE_CHECKING:
    from .agent_sync import Sync


def workflow(text: object) -> bool:
    """Only a visible, single-line command can be handed to the other editor."""
    if not isinstance(text, str) or not text.isprintable() or not safe(text, 4000):
        return False
    return (text in ('/kanban', '/kanban needs', '/kanban resume', '/dag', '/persistent', '/persistent status')
            or text in ('/persistent pause', '/persistent resume', '/persistent stop')
            or text.rstrip().startswith(('/dag ', '/agents ')))


def _task(board: Board, arg: str, revision: int | None) -> Record:
    if not arg:
        return board.call('omh_task_list', {})
    if revision is None:
        raise ValueError('Read the board before changing it')
    action, _, value = arg.partition(' ')
    if action == 'add':
        return board.call('omh_task_create', {'revision': revision, 'title': value})
    if action not in ('claim', 'done', 'block', 'release') or not value.isdecimal() or len(value) > 2:
        raise ValueError('Invalid action')
    args = {'revision': revision, 'task': int(value)}
    if action == 'claim':
        return board.call('omh_task_claim', args)
    status = {'done': 'done', 'block': 'blocked', 'release': 'pending'}[action]
    return board.call('omh_task_update', {**args, 'status': status})


def _steps(plan: Record) -> list[str]:
    lines = [plan['goal']]
    for i, step in enumerate(plan['steps'], 1):
        note = step.get('note')
        lines.append(f"{i}. [{step['status']}] {step['title']}" + (f' · {note}' if note else ''))
    return lines


@dataclass
class Work:
    revision: int | None = None
    tasks: list[tuple[str, str]] = field(default_factory=list)

    def report(self, name: str, arg: str, native: list[str], sync: Sync | None) -> list[str]:
        lines = ['Antigravity plan', *native] if name == '/todos' and native else []
        if not sync or not sync.link.agy:
            if not lines:
                lines.append('No shared work open. Choose Sync at entry and send a message to establish a pair.')
            if name == '/kanban':
                lines.append('Use /kanban hermes for the native Hermes board.')
            return lines
        sync.open()  # validates that this is still the same pair, including after a compression
        board = sync.board
        if board is None:
            raise ValueError('No board')
        if name == '/kanban':
            work = _task(board, arg, self.revision)
            if sync.current() is not board:
                raise ValueError('Board changed')
            self.tasks.clear()
            self.revision = work['revision']
            lines = [f'Shared tasks · revision {self.revision} · not the Hermes dispatcher',
                     '/kanban add TITLE · claim ID · block ID · release ID · done ID · hermes for native tickets']
            for status in ('active', 'blocked', 'pending', 'done'):
                for row in work.get('tasks', []):
                    if row['status'] == status:
                        owner = row.get('owner') or 'unassigned'
                        lines.append(f"#{row['id']} [{status}] {row['title']} · {owner}")
                        self.tasks.append((clean_text(lines[-1]), str(row['id'])))
                        if row.get('note'):
                            lines.append('  ' + row['note'])
        else:
            work = board.call('omh_handoff_read', {})
            hermes = work.get('hermes', {})
            if name == '/todos':
                if plan := work.get('plan'):
                    lines.extend(['Shared plan', *_steps(plan)])
                if (todos := hermes.get('todos')) and todos != work.get('plan'):
                    lines.extend(['Hermes checkpoint', *_steps(todos)])
            if graph := hermes.get('dag'):
                lines.append('Hermes DAG checkpoint · ' + graph['run'])
                lines.extend(f"{lane['id']} [{lane['state']}] {lane['label']}" for lane in graph['lanes'])
            if not lines:
                lines.append('No plan or delegation checkpoint yet.')
        return [clean_text(line) for line in lines]
