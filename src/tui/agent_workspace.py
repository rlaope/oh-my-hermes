"""Local controls for an already confirmed visit. Never dispatch a turn or grant permission."""
from __future__ import annotations

import re

from ..mcp.agent_work import ACTORS, OBJECTIVES, Board, Record, StaleRevision, safe
from . import agent_objectives as objectives
from .agent_sync import ERRORS, ProjectMemory, Sync, _native, _text, budget, context, projection

TODO_HELP = [
    '/todos plan REV GOAL | STEP | STEP … · replaces the shared plan only',
    '/todos step REV ID pending|active|blocked|done [NOTE]',
    '/todos add REV TITLE · claim REV ID · block|release|done REV ID [NOTE]',
    *objectives.HELP,
]
SYNC_HELP = '/sync status · diff · budget · preview · handoff · refresh · pause · resume · off'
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
    if not safe(arg, 10000) or len(arg.splitlines()) != 1:
        raise ValueError('Invalid shared work edit')
    action, revision, value = arg.split(maxsplit=2)
    if not re.fullmatch(r'[0-9]{1,16}', revision):
        raise ValueError('Invalid revision')
    if not all(_text(item) for item in (value.split('|') if action == 'plan' else [value])):
        raise ValueError('Unsafe shared work edit')
    args = {'revision': int(revision)}
    if action in OBJECTIVES:
        board.objective(int(revision), action, value)
    elif action == 'plan':
        goal, *steps = (part.strip() for part in value.split('|'))
        board.call('omh_plan_upsert', dict(args, goal=goal, steps=steps))
    elif action == 'add':
        board.call('omh_task_create', dict(args, title=value))
    else:
        index, _, rest = value.partition(' ')
        if not re.fullmatch(r'[1-9][0-9]?', index):
            raise ValueError('Invalid item')
        if action == 'depends':
            ids = [] if rest == 'none' else rest.split()
            if (not rest or len(ids) > 63 or any(not re.fullmatch(r'[1-9][0-9]?', item) for item in ids)):
                raise ValueError('Invalid prerequisites')
            board.dependencies(int(revision), int(index), [int(item) for item in ids])
            return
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
        # Never hide the parent of the next /subgoal in the compact view.
        goal = objectives.latest(rows) if tasks else None
        indexed.sort(key=lambda pair: (pair[1] is not goal, pair[1].get('status') not in ('blocked', 'active')))
    lines = []
    for index, row in indexed[:limit]:
        if tasks:
            lines.append(objectives.task_line(row))
        else:
            line = f"{index}. [{row.get('status', '?')}] {row.get('title', 'withheld')}"
            lines.append(' · '.join(part for part in (line, row.get('by'), row.get('note')) if part))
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


def _work(sync: Sync, board: Board, name: str) -> list[str]:
    row = board._load()  # one guarded read for all sections, versions and the displayed revision
    data, versions = projection(row['data']), row['versions']
    lines = [f"Shared workspace · revision {row['revision']} · checkpoints, not live proof or dispatch"]
    if name in ('/goal', '/subgoal'):
        lines.extend(objectives.goals(data.get('tasks', []), subgoals=name == '/subgoal'))
    else:
        overview = name == '/workspace'
        if overview:
            lines.extend(_overview(data, versions))
        if board.actor == 'hermes':
            _, plan = _native(sync.link, include_graph=False)
            data.setdefault('hermes', {})['todos'] = plan
        lines.extend(_plans(data, versions, compact=overview, local_hermes=board.actor == 'hermes'))
        lines.extend(['/goal shows current objectives · /todos shows all steps and tasks',
                      '/sync refresh updates metadata · /sync handoff prepares a local summary'] if overview else TODO_HELP)
    sync.workspace_revision = row['revision']
    return lines


def _report(sync: Sync, board: Board, name: str, arg: str) -> list[str]:
    if name == '/workspace' and arg:
        page, _, arg = arg.partition(' ')
        if page not in ('goal', 'subgoal', 'handoff'):
            return ['Use /workspace without arguments.']
        name = '/' + page
    if name == '/memory':
        try:
            return _memory(board, arg)
        except ERRORS:
            return ['Project memory unavailable. Check the project, policy and record ID.', MEMORY_HELP]
    if name == '/sync' and arg.startswith('resolve '):
        ref, _, choice = arg.removeprefix('resolve ').partition(' ')
        if not sync.conflict or ref != sync.conflict[0] or choice not in ('apply', 'keep'):
            return ['Resolution refused. Use the current comparison or review /todos.']
        arg, sync.conflict = sync.conflict[1], None
        if choice == 'keep':
            return ['Kept current work. No edit applied.', *_work(sync, board, '/todos')]
        name = '/todos'  # replay only the reviewed edit with its exact revision, through the normal checks
    if name in ('/workspace', '/todos', '/goal', '/subgoal'):
        if arg:
            sync.conflict = None
            if name in ('/goal', '/subgoal'):
                revision = sync.workspace_revision
                if revision is None:
                    revision = board.call('omh_task_list', {})['revision']
                arg = f'{name[1:]} {revision} {arg}'
            try:
                _edit(board, arg)
            except StaleRevision:
                return objectives.conflict(sync, board, arg)
            except (ValueError, KeyError):
                return ['Edit refused. Check the revision, goal, prerequisites and owner with /todos.', *TODO_HELP]
        return _work(sync, board, name)
    if (name == '/handoff' and not arg) or (name == '/sync' and arg == 'handoff'):
        return objectives.handoff(board)
    if name == '/sync':
        if arg == 'diff':
            return objectives.diff(board)
        if arg == 'budget':
            return budget(board, sync.initial)
        if arg == 'preview':
            revision, quote = context(board, sync.initial)
            return [f'Next message · revision {revision} · nothing sent',
                    *(quote.splitlines() if quote else ['No changes to share.'])]
        if arg == 'refresh':
            sync.refresh()
            revision = board.call('omh_handoff_read', {})['revision']
            return [f'Sync metadata refreshed · revision {revision} · nothing sent.']
        if arg in ('', 'status', 'resume'):
            row = board._load()
            seen = row['seen'].get(board.actor, 0)
            return [f"Sync active · {board.actor} · revision {row['revision']} · acknowledged {seen}", SYNC_HELP]
        return [SYNC_HELP]
    return ['Use /sync, /workspace, /goal, /subgoal, /todos or /memory.']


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
            if name == '/sync' and arg == 'pause':
                sync.pause()
                return ['Sync paused for this pair. Use /sync resume or /sync off.']
            lines = _report(sync, board, name, arg)
            if sync.current() is not board:
                raise ValueError('Sync visit changed')
            return lines
        except ERRORS:
            return ['No active sync here. Reopen the paired chat with Sync and send a message first.']
