"""Display only projected fields from the paired board, never private dialogue or live work."""
from __future__ import annotations

from itertools import zip_longest
import secrets

from ..mcp.agent_work import ACTORS, OBJECTIVES, Board, Record
from .agent_sync import Sync, projection
from .width import cell_width, wrap

HELP = [
    '/goal TEXT starts a shared goal · /subgoal TEXT adds to the latest goal if open',
    '/todos criterion REV TEXT · /todos milestone REV TEXT · /todos for all tasks',
    '/todos depends REV ID PREREQ [PREREQ …] · use none to clear · unclaimed tasks only',
]
_LABEL = {'goal': 'Goal', 'subgoal': 'Subgoal', 'criterion': 'Acceptance criterion', 'milestone': 'Milestone'}


def task_line(task: Record) -> str:
    kind = _LABEL.get(task.get('kind'))
    label = (kind + ' ' if kind else '') + f"#{task['id']}"
    parts = [f"{label} [{task['status']}] {task.get('title', 'withheld')}", task.get('owner') or 'unassigned']
    if 'parent' in task:
        parts.append(f"goal #{task['parent']}")
    if deps := task.get('depends_on'):
        parts.append('depends on ' + ', '.join(f'#{i}' for i in deps))
    if note := task.get('note'):
        parts.append(note)
    return ' · '.join(parts)


def latest(tasks: list[Record]) -> Record | None:
    return next((task for task in reversed(tasks) if task.get('kind') == 'goal'), None)


def goals(tasks: list[Record], *, subgoals: bool) -> list[str]:
    goal = latest(tasks)
    if not goal:
        return ['No shared goal yet.', *HELP]
    children = [task_line(t) for t in tasks if t.get('parent') == goal['id']
                and (not subgoals or t['kind'] == 'subgoal')]
    if subgoals and not children:
        children.append('No subgoals recorded for this goal.')
    return [task_line(goal), *children, *HELP]


def _short(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit - 1] + '…'


def diff(board: Board) -> list[str]:
    """Only section versions survive; don't imply that historical field values are stored."""
    row = board._load()
    seen = row['seen'].get(board.actor, 0)
    versions = row['versions']
    data = projection({k: v for k, v in row['data'].items() if k != board.actor and versions[k] > seen})
    lines = [f"Sync diff · acknowledged r{seen} → r{row['revision']} · changed sections, nothing sent"]
    for key, value in data.items():
        if key in ACTORS:
            details = ['checkpoint', value.get('branch'), value.get('dag', {}).get('run')]
            if files := value.get('changed_files'):
                details.append('changed files: ' + ', '.join(files))
            if 'recent' in value:
                details.append(f"{len(value['recent'])} excerpts")
            if 'todos' in value:
                details.append(f"{len(value['todos']['steps'])} plan steps")
        elif key == 'plan':
            details = [value.get('goal'), f"{len(value['steps'])} steps",
                       *(f"[{s.get('status', '?')}] {s.get('title', 'withheld')}" for s in value['steps'])]
        elif key == 'tasks':
            details = [f'{len(value)} tasks', *(task_line(t) for t in value)]
        else:
            details = [value.get('summary'), value.get('decisions'), value.get('blocker'), value.get('next')]
        text = ' · '.join(part for part in details if part)
        lines.append(f'{key} r{versions[key]} · {_short(text, 320) or "withheld"}')
    return [*lines, '/sync preview shows the pending quote.' if data else 'No changes to share.']


def handoff(board: Board) -> list[str]:
    """Prepare a local digest; do not write a handoff, consult native records, or update delivery."""
    row = board._load()
    data = projection(row['data'])
    plan = data.get('plan', {})
    tasks = data.get('tasks', [])
    saved = data.get('handoff', {})
    dag = data.get('hermes', {}).get('dag', {})
    lines = [f"Prepared handoff · shared revision {row['revision']} · nothing sent or saved",
             'Reported checkpoints only, not independent proof.']
    if goal := (latest(tasks) or {}).get('title') or plan.get('goal'):
        lines.append('Latest goal · ' + _short(goal, 140))
    if 'summary' in saved:
        lines.append('Last handoff · ' + _short(saved['summary'], 160))
    completed = [f"Step {i}: {s.get('title', 'withheld')}" for i, s in enumerate(plan.get('steps', []), 1)
                 if s.get('status') == 'done']
    completed.extend(f"#{t['id']}: {t.get('title', 'withheld')}" for t in tasks if t['status'] == 'done')
    lines.append('Completed on this board · ' + ('; '.join(_short(t, 80) for t in completed[:5]) or 'none reported'))
    if len(completed) > 5:
        lines.append(f'… {len(completed) - 5} more · /todos')
    remaining = [f"#{t['id']}: {t.get('title', 'withheld')} [{t['status']}]" for t in tasks if t['status'] != 'done']
    remaining.extend(f"Step {i} [{s['status']}]" for i, s in enumerate(plan.get('steps', []), 1)
                     if s['status'] != 'done')
    if remaining:
        lines.append('Remaining · ' + '; '.join(_short(t, 50) for t in remaining[:3]))
        if len(remaining) > 3:
            lines.append(f'… {len(remaining) - 3} more · /todos')
    lines.append('Decisions · ' + _short(saved.get('decisions', 'none recorded'), 240))
    if dag:
        facts = ' · '.join(dag[k] for k in ('run', 'verdict', 'criteria') if dag.get(k))
        if facts:
            lines.append('DAG checkpoint · ' + _short(facts, 240))
    checks = [lane for lane in dag.get('lanes', []) if lane.get('role') == 'verify']
    checks.sort(key=lambda lane: lane['state'] == 'done')
    evidence = [_short(lane['id'] or 'unnamed', 48) + f" [{_short(lane['state'] or 'unknown', 32)}]"
                + (' (handoff not checked)' if lane.get('handoff_checked') is False else '') for lane in checks[:4]]
    if len(checks) > 4:
        evidence.append(f'… {len(checks) - 4} more · /workspace')
    lines.append('Verification lanes · ' + ('; '.join(evidence) or 'not observed'))
    for key in ('blocker', 'next'):
        if key in saved:
            lines.append(key.title() + ' · ' + _short(saved[key], 140))
    return lines


def _columns(left: str, right: str) -> list[str]:
    return [a + ' ' * (32 - cell_width(a)) + ' │ ' + b
            for a, b in zip_longest(wrap(left, 32), wrap(right, 32), fillvalue='')]


def conflict(sync: Sync, board: Board, arg: str) -> list[str]:
    """Keep one inert proposal in this visit. Even a second conflict at the same revision gets a new ID."""
    action, stale, value = arg.split(maxsplit=2)
    row = board._load()
    revision = row['revision']
    data = projection(row['data'])
    tasks = data.get('tasks', [])
    plan = data.get('plan', {})
    steps = plan.get('steps', [])
    lines = [f'Edit refused · stale revision {stale}. Review the shared board with /todos.',
             *_columns(f'Current r{revision}', 'Proposed edit')]
    if action in ('plan', 'step'):
        if action == 'plan':
            goal, *proposed = (item.strip() for item in value.split('|'))
            lines.extend(_columns(plan.get('goal', 'No shared plan'), 'Replace plan: ' + goal))
            indices = range(max(len(steps), len(proposed)))
        else:
            index, _, edit = value.partition(' ')
            indices = [int(index) - 1]
        for i in indices:
            step = steps[i] if i < len(steps) else {}
            current = ' · '.join(s for s in (step.get('title'), step.get('status'), step.get('by')) if s)
            if note := step.get('note'):
                current += '\n' + note
            change = edit if action == 'step' else (proposed[i] if i < len(proposed) else 'remove')
            lines.extend(_columns(f'{i + 1}. {current or "—"}', f'{i + 1}. {change}'))
    else:
        if action in OBJECTIVES:
            current = latest(tasks)
        elif action == 'add':
            current = tasks[-1] if tasks else None
        else:
            index = int(value.partition(' ')[0])
            current = next((t for t in tasks if t['id'] == index), None)
        lines.extend(_columns(task_line(current) if current else 'No current item', f'{action} {value}'))
    if len(lines) > 80:
        return [*lines[:80], '… partial comparison. Re-enter the full edit after reviewing /todos.']
    ref = f'{revision}-{secrets.token_hex(3)}'
    sync.conflict = (ref, f'{action} {revision} {value}')
    return [*lines, f'/sync resolve {ref} keep · discard this edit',
            f'/sync resolve {ref} apply · recheck revision, item and owner']
