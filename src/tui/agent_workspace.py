"""Local controls for an already confirmed visit. Never dispatch a turn or grant permission."""
from __future__ import annotations

import re

from ..mcp.agent_work import ACTORS, Board, Record, safe
from .agent_sync import ERRORS, ProjectMemory, Sync, _native, _text, context, projection

TODO_HELP = [
    '/todos plan REV GOAL | STEP | STEP … · replaces the shared plan only',
    '/todos step REV ID pending|active|blocked|done [NOTE]',
    '/todos add REV TITLE · claim REV ID · block|release|done REV ID [NOTE]',
]
MEMORY_HELP = '/memory list · search TEXT · read mem_ID · capture FACT (propose for review only)'


def _memory(board: Board, arg: str) -> list[str]:
    action, _, value = (arg or 'list').partition(' ')
    if not ((action == 'list' and not value) or
            (action in ('search', 'read', 'capture') and safe(value, 500) and _text(value))):
        return [MEMORY_HELP]
    project = ProjectMemory(board)
    if action == 'capture':
        candidate = project.propose(value)
        if candidate:
            return [f'Project memory · {candidate} pending review. Not approved or shared.']
        return ['No new project memory proposed. Check for a duplicate or a policy restriction.']
    if action == 'read':
        records = project.records(record_id=value)
    else:
        records = project.records(query=value)
    lines = ['Approved project memory · reference only']
    for item in records:
        state = _text(item['freshness'].get('state')) or 'unknown'
        summary = _text(item['summary'], 500 if action == 'read' else 180)
        lines.append(f"{item['record_id']} · {_text(item.get('record_type'))} · {state} · {summary}")
    if not records:
        lines.append('No matching approved project memory.')
    return [*lines, MEMORY_HELP]


def _edit(board: Board, arg: str) -> None:
    """Every edit carries the revision the person saw. The board checks it and the owner under lock."""
    if not safe(arg, 10000):
        raise ValueError('Invalid shared work edit')
    action, revision, value = arg.split(maxsplit=2)
    if not re.fullmatch(r'[0-9]{1,16}', revision):
        raise ValueError('Invalid revision')
    args = {'revision': int(revision)}
    if action == 'plan':
        goal, *steps = (part.strip() for part in value.split('|'))
        board.call('omh_plan_upsert', dict(args, goal=goal, steps=steps))
    elif action == 'add':
        board.call('omh_task_create', dict(args, title=value))
    else:
        index, _, rest = value.partition(' ')
        if not re.fullmatch(r'[1-9][0-9]?', index):
            raise ValueError('Invalid item')
        if action == 'step':
            status, _, note = rest.strip().partition(' ')
            args.update(step=int(index), status=status)
            name = 'omh_plan_step_update'
        elif action == 'claim' and not rest:
            board.call('omh_task_claim', dict(args, task=int(index)))
            return
        else:
            status = {'block': 'blocked', 'release': 'pending', 'done': 'done'}[action]
            args.update(task=int(index), status=status)
            note, name = rest, 'omh_task_update'
        if note.strip():
            args['note'] = note.strip()
        board.call(name, args)


def _items(rows: list[Record], *, tasks: bool = False, limit: int) -> list[str]:
    indexed = list(enumerate(rows, 1))
    if len(rows) > limit:
        indexed.sort(key=lambda pair: pair[1].get('status') not in ('blocked', 'active'))
    lines = []
    for index, row in indexed[:limit]:
        label = f"#{row['id']}" if tasks else f'{index}.'
        owner = (row.get('owner') or 'unassigned') if tasks else row.get('by')
        line = f"{label} [{row.get('status', '?')}] {row.get('title', 'withheld')}"
        lines.append(' · '.join(part for part in (line, owner, row.get('note')) if part))
    if len(rows) > limit:
        lines.append(f'… {len(rows) - limit} more · /todos for the full board')
    return lines


def _plans(data: Record, versions: Record, *, compact: bool, local_hermes: bool) -> list[str]:
    limit = 4 if compact else 64
    lines = []
    plan = data.get('plan')
    if plan:
        lines.append(f"Shared plan r{versions['plan']} · {plan.get('goal', 'withheld')}")
        lines.extend(_items(plan['steps'], limit=limit))
    else:
        lines.append('No shared plan yet.')
    for actor in ACTORS:
        native = data.get(actor, {}).get('todos')
        if native:
            source = 'local' if local_hermes and actor == 'hermes' else f'checkpoint r{versions[actor]}'
            label = f'{actor.title()} plan · {source}'
            if native == plan:
                lines.append(f'{label} · same as shared plan')
            else:
                lines.append(f"{label} · {native.get('goal', 'withheld')}")
                lines.extend(_items(native['steps'], limit=limit))
    if tasks := data.get('tasks'):
        lines.append(f"Shared tasks r{versions['tasks']} · owner and status")
        lines.extend(_items(tasks, tasks=True, limit=limit))
    else:
        lines.append('No shared tasks yet.')
    return lines


def _overview(data: Record, versions: Record) -> list[str]:
    lines = []
    for actor in ACTORS:
        snapshot = data.get(actor, {})
        if goal := snapshot.get('goal'):
            lines.append(f'{actor.title()} goal r{versions[actor]} · {goal}')
    handoff = data.get('handoff', {})
    if handoff:
        lines.append(f"Handoff r{versions['handoff']} · {handoff.get('by', '?')} · {handoff.get('summary', 'withheld')}")
    else:
        lines.append('No handoff yet.')
    for key, label in (('decisions', 'Decisions'), ('blocker', 'Blocker'), ('next', 'Next')):
        if value := handoff.get(key):
            lines.append(f'{label} · {value}')
    notes = [handoff.get(key, '') for key in ('next', 'blocker', 'summary')]
    for row in [*data.get('tasks', []), *data.get('plan', {}).get('steps', [])]:
        if row.get('status') == 'blocked':
            notes.append(row.get('note', ''))
    questions = [note for note in notes if '?' in note or '？' in note]
    lines.append('Unresolved questions · ' + (' · '.join(questions[:3]) or 'none recorded'))
    dag = data.get('hermes', {}).get('dag', {})
    if dag:
        lines.append(' · '.join(value for value in (f"DAG checkpoint r{versions['hermes']}", dag.get('run'),
                                                    dag.get('verdict'), dag.get('criteria')) if value))
    for role, label in (('review', 'Review'), ('verify', 'Test / verification')):
        lanes = [f"{lane['id']} [{lane['state']}]" + (' (handoff not checked)' if lane.get('handoff_checked') is False else '')
                 for lane in dag.get('lanes', []) if lane.get('role') == role]
        lines.append(f'{label} evidence · ' + ('reported lanes: ' + ', '.join(lanes) if lanes else 'not observed'))
    for actor in ACTORS:
        row = data.get(actor, {})
        if not row.get('branch'):
            lines.append(f'{actor.title()} branch and changed files · unavailable')
            continue
        files = ', '.join(row.get('changed_files', [])) or 'none reported'
        suffix = ' (partial)' if row.get('partial') else ''
        lines.append(f"{actor.title()} r{versions[actor]} · branch {row['branch']} · changed files{suffix}: {files}")
    return lines


def _work(sync: Sync, *, overview: bool) -> list[str]:
    board = sync.current()
    row = board._load()  # one guarded read for all sections, versions and the displayed revision
    data, versions = projection(row['data']), row['versions']
    lines = [f"Shared workspace · revision {row['revision']} · checkpoints, not live proof or dispatch"]
    if overview:
        lines.extend(_overview(data, versions))
    if board.actor == 'hermes':
        _, plan = _native(sync.link, include_graph=False)
        data.setdefault('hermes', {})['todos'] = plan
        sync.current()
    lines.extend(_plans(data, versions, compact=overview, local_hermes=board.actor == 'hermes'))
    lines.extend(['/sync refresh updates metadata · /todos shows all steps and tasks'] if overview else TODO_HELP)
    return lines


class Workspace:
    def report(self, sync: Sync | None, name: str, arg: str) -> list[str]:
        if sync is None or not sync.link.sync:
            return ['Sync off. Choose Sync at entry and establish a pair first.']
        arg = arg.strip()
        try:
            if sync.paused:
                if name == '/sync' and arg == 'resume':
                    sync.resume()
                    return ['Sync resumed. Changes join the next ordinary message. Nothing sent.']
                return ['Sync paused for this pair. Use /sync resume or /sync off.']
            board = sync.current()
            if name == '/memory':
                try:
                    lines = _memory(board, arg)
                except ERRORS:
                    return ['Project memory unavailable. Check the project, policy and record ID.', MEMORY_HELP]
                sync.current()
                return lines
            if name == '/workspace':
                return ['Use /workspace without arguments.'] if arg else _work(sync, overview=True)
            if name == '/todos':
                if arg:
                    try:
                        _edit(board, arg)
                    except (ValueError, KeyError):
                        return ['Edit refused. Check the revision, item and owner with /todos.', *TODO_HELP]
                return _work(sync, overview=False)
            if name == '/sync':
                if arg == 'pause':
                    sync.pause()
                    return ['Sync paused for this pair. Use /sync resume or /sync off.']
                if arg == 'preview':
                    revision, quote = context(board, sync.initial)
                    sync.current()
                    return [f'Next message · revision {revision} · nothing sent',
                            *(quote.splitlines() if quote else ['No changes to share.'])]
                if arg == 'refresh':
                    sync.refresh()
                    revision = board.call('omh_handoff_read', {})['revision']
                    return [f'Sync metadata refreshed · revision {revision} · nothing sent.']
                if arg in ('', 'status', 'resume'):
                    row = board._load()
                    seen = row['seen'].get(board.actor, 0)
                    return [f"Sync active · {board.actor} · revision {row['revision']} · acknowledged {seen}",
                            '/sync preview · refresh · pause · off']
                return ['Use /sync status, preview, refresh, pause, resume or off.']
            return ['Use /sync, /workspace, /todos or /memory.']
        except ERRORS:
            return ['No active sync here. Reopen the paired chat with Sync and send a message first.']
