"""Read-only, visit-local dashboard rows. Call on the browser worker, never during paint.

No HUD (its fan-out cache writes), profile discovery, gateway calls, commands or
transcript replay. Refresh means another read, not a claim that saved work is live.
"""
from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import time
from typing import TYPE_CHECKING, Any

from .fuzzy import search_key

if TYPE_CHECKING:
    from .agent_switch import Link


_MAX_ROWS = 200
_MAX_CHARS = 320
_TICKET_LIMIT = 120
_Details = list[tuple[str, list[str]]]
# delegation_ledger.exit_of: child budget exhaustion, not a gateway transcript tail.
_LEDGER_EXIT_TRUNCATED = 'truncated'
_READ_ERRORS = (OSError, sqlite3.Error, ValueError, TypeError, LookupError, ArithmeticError,
                RuntimeError, AttributeError, StopIteration)


def _text(value: object, limit: int = 120) -> str:
    from ..mcp.agent_work import safe
    from .places_store import sanitize_inline

    if not isinstance(value, str) or not value:
        return ''
    if len(value) > 8192:
        return '[omitted]'
    text = sanitize_inline(value, max_chars=8192)
    if not text:
        return ''
    if not text.isprintable() or not safe(text, 8192) or 'PRIVATE KEY' in text:
        return '[redacted]'
    return text if len(text) <= limit else text[:limit - 1] + '…'


def _when(value: object) -> str:
    from .places_store import parse_strict_iso_timestamp

    ts = parse_strict_iso_timestamp(value)
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(ts)) if ts else 'time unknown'


def _directory(path: Path) -> None:
    # Resolving an ordinary Windows 8.3 path can change its spelling. Inspect
    # each component instead, stopping before a link, junction or missing tail.
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('Untrusted directory')
    for directory in (*reversed(path.parents), path):
        try:
            info = directory.lstat()
        except FileNotFoundError:
            return
        if not stat.S_ISDIR(info.st_mode) or _reparse(info):
            raise ValueError('Untrusted directory')


def _reparse(info: os.stat_result) -> bool:
    return bool(getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _regular(path: Path) -> bool:
    _directory(path.parent)
    return _regular_leaf(path)


def _regular_leaf(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or _reparse(info):
        raise ValueError('Not a regular file')
    return True


def _database(path: Path) -> bool:
    if not _regular(path):
        return False
    for suffix in ('-wal', '-shm', '-journal'):
        _regular_leaf(path.with_name(path.name + suffix))
    return True


@dataclass(frozen=True)
class _Scope:
    link: Link
    home: Path
    omh: Path
    profile: str
    sessions: tuple[str, ...]
    project: str
    infer_project_from: tuple[str | None, str | None] | None
    db: sqlite3.Connection | None


def _scope(link: Link, stack: ExitStack) -> _Scope:
    from ..plugin_bundle.omh import live_session
    from .agent_switch import _hermes_id
    from .bot_board import _columns
    from .profile_sessions import _NOISE, _store, visible_session
    from .session_projects import _profile

    sid = link.hermes
    if link.sync is not True or link.detached or link.unlinked or not _hermes_id(sid) or not link.agy:
        raise ValueError('No confirmed pair')
    home, omh = link.paths.hermes_home, link.paths.omh_home
    _directory(home)
    _directory(omh)
    _directory(link.cwd)
    if not _regular(link.index):
        raise ValueError('No pair index')
    pairs = link.pairs()
    if link.agy not in pairs.values():
        raise ValueError('Not paired here')
    db = None
    project = ''
    infer_project_from = None
    earlier: list[str] = []
    if _database(home / 'state.db'):
        # Use the picker's immutable-idle / existing-WAL transaction even for
        # lineage. Plain mode=ro can *create* WAL sidecars on an idle database.
        db, _ = stack.enter_context(_store(home))
        cols = _columns(db, 'sessions')
        fields = ', '.join('s.' + k if k in cols else 'NULL' for k in ('source', 'cwd', 'project_id', 'git_repo_root'))
        row = db.execute(f'SELECT {fields} FROM sessions s WHERE s.id COLLATE BINARY = ?' + visible_session(cols),
                         (sid,)).fetchone()
        if not row or str(row[0]).strip().lower() in _NOISE or (row[1] and Path(row[1]) != link.cwd):
            raise ValueError('Not this visible session')
        project = row[2] if isinstance(row[2], str) else ''
        # An empty id opts out. Even a stored id needs the current profile's catalog.
        if 'project_id' in cols and (row[2] is None or project.strip()):
            infer_project_from = row[1], row[3]
        if select := live_session._lineage_select(db):
            live_session._walk_back(db, select, sid, earlier)
    sessions = (sid, *earlier)
    if next((v for k, v in reversed(pairs.items()) if k in sessions), None) != link.agy:
        raise ValueError('Pair changed')
    return _Scope(link, home, omh, _profile(home), sessions, project, infer_project_from, db)


def _ledgers(scope: _Scope) -> dict[str, dict[str, Any]]:
    from ..plugin_bundle.omh import delegation_ledger as ledger

    records = {}
    for sid in scope.sessions[:8]:
        if _regular(ledger.ledger_path(scope.omh, sid)):
            record = ledger.read_ledger(scope.omh, sid)
            if not record:
                raise ValueError('Unreadable ledger')
            records[sid] = record
    stops = [stop for r in records.values() for stop in r['unjoined_stops']]
    for record in records.values():
        record['children'] = [ledger.with_unjoined_stop(c, stops) for c in record['children']
                              if c['parent_session_id'] in scope.sessions]
    return records


def _agents(scope: _Scope, query: str) -> list[str]:
    from ..plugin_bundle.omh import delegation_graph as graph
    from .bot_board import _columns

    children = {c['child_session_id']: c for r in _ledgers(scope).values() for c in r['children']}
    facts = {'read': False, 'sessions': {}, 'usage': {}, 'delegations': {}}
    db = scope.db
    if db is not None and {'model_config', 'started_at'} <= _columns(db, 'sessions'):
        # Select native workers even before a stop hook, and never look up a
        # session's model or opening title solely on the strength of a log ID.
        owned = db.execute('''SELECT id, started_at FROM sessions
            WHERE CASE WHEN json_valid(model_config) THEN json_extract(model_config,'$._delegate_from') END
            IN (SELECT value FROM json_each(?)) ORDER BY started_at DESC LIMIT 128''',
                           (json.dumps(scope.sessions),)).fetchall()
        for child, started in owned:
            if isinstance(child, str) and isinstance(started, (int, float)):
                children.setdefault(child, dict(child_session_id=child, subagent_id=child, started_at=started))
        facts = graph.state_facts(scope.home, [child for child, _ in owned],
                                  [c['delegation_id'] for c in children.values() if 'delegation_id' in c], connection=db)
    rows = ['Agents · recent session workers · Hermes activity and OMH stop records']
    now = time.time()
    for child in sorted(children.values(), key=lambda c: -c['started_at']):
        child = graph._with_unit_close(child, facts)
        sid = child['child_session_id']
        state, status, elapsed = graph._child_state(child, facts, now)
        result = child.get('exit', {})
        fields = [_text(child['subagent_id']), 'stale · no news' if status == 'no news' else status,
                  _text(graph._observed_model(sid, facts)), _text(child.get('role'))]
        if dag := child.get('dag'):
            fields.append(f"{dag['run']}/{dag['node']}")
        if elapsed is not None:
            fields.append(f'{elapsed:.0f}s')
        if tokens := facts['sessions'].get(sid, {}).get('output_tokens'):
            fields.append(f'{tokens} tokens out')
        if reason := _text(result.get('exit_reason')):
            fields.append('result: ' + reason)
        if result.get(_LEDGER_EXIT_TRUNCATED) is True:
            fields.append('truncated')
        if result.get('schema_valid') is False:
            fields.append('invalid result')
        if query:
            fields.extend((_text(sid), _text(facts.get('openers', {}).get(sid))))
        rows.append(' · '.join(filter(None, fields)))
    return rows if children else [rows[0], 'No worker records observed.']


def _tag(*parts: object) -> str:
    # Disambiguate duplicate run names across compressions and same-name
    # media references without showing session IDs or parent directories.
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:12]


def _dag(scope: _Scope, query: str, *, entries: _Details | None = None) -> list[str]:
    from ..plugin_bundle.omh import dag_run as dag, delegation_graph as graph

    ledgers = _ledgers(scope)
    records = []
    partial = len(scope.sessions) > 8
    for sid in scope.sessions[:8]:
        _directory(dag.session_dir(scope.omh, sid))
        runs, error, cut, unreadable = graph._read_segment_runs_checked(scope.omh, sid, limit=16)
        partial |= bool(error or cut or unreadable)
        records.extend(record for record, path in runs if _regular_leaf(path) and (
            not record.get('workspace_root') or record['workspace_root'] == str(scope.link.cwd)))
    rows = ['DAG · saved session runs · tests at settlement, not a live workspace check']
    if partial:
        rows.append('Partial history · older or unreadable records unavailable.')
    now = time.time()
    exact = any(r['run'] == query for r in records)
    for record in sorted(records, key=lambda r: r.get('updated_at', 0), reverse=True):
        run, owner = record['run'], record['session_id']
        if exact and run != query:
            continue
        workers = graph._children_for_run(ledgers, record, owner, sum(r['run'] == run for r in records) > 1)
        derived = dag.derive(record, workers, now)
        pruned = graph._is_ledger_pruned(record, workers, ledgers, owner, now)
        state = graph._effective_run_state(record, derived, pruned)
        verdict, reasons = dag.goal_verdict(record, derived)
        criteria = dag.criteria_view(record, derived)
        verdict = dag.shown_verdict(verdict, criteria)
        title = f"{run} · {graph.dag_graph_name(record)} · {state} · {verdict} · {_when(record.get('updated_at'))}"
        counts = dag.counts(record, derived)
        if counts['total']:
            title += f" · {counts['done']}/{counts['total']} done"
        for key in ('running', 'failed', 'parked', 'stopped', 'carried'):
            if counts.get(key):
                title += f' · {counts[key]} {key}'
        if criteria:
            title += ' · ' + dag.criteria_count(criteria)
        if pruned:
            title += ' · stale worker telemetry'
        if query == 'runs':
            rows.append(title)
            continue
        detail = []
        if reasons:
            detail.append('Evidence: ' + ', '.join(reasons))
        for criterion in (criteria or {}).get('items', []):
            detail.append(f"Test {criterion['id']} · {criterion['status']} · {criterion['evidence']} · "
                          + _text(criterion['text']))
        evidence = detail[:16]
        for node, source in zip(dag.node_rows(record, derived, now), record['nodes'], strict=True):
            line = f"{node['id']} · {node['state']} · {_text(node['label'])} · attempt count {node['attempts']}"
            if node['depends_on']:
                line += ' · depends on ' + ', '.join(node['depends_on'])
            if node.get('waits_on'):
                line += ' · waiting for ' + ', '.join(node['waits_on'])
            if node.get('held_by'):
                line += ' · held by ' + ', '.join(node['held_by'])
            if 'open_for_s' in node:
                line += ' · open for ' + dag.age_text(node['open_for_s'])
            if node.get('handoff_checked') is False:
                line += ' · handoff not checked'
            if node.get('reason'):
                line += ' · ' + _text(node['reason'])
            detail.append(line)
            if entries is not None:
                label = f"{run}/{node['id']}@{_tag(owner)} · {_text(node['label'])}"
                meta = f"Stage {node['stage']} · category {node['category']}"
                if source.get('role'):
                    meta += ' · role ' + source['role']
                if 'repair_cycles_left' in node:
                    meta += f" · {node['repair_cycles_left']} repair cycles left"
                preview = [title, line, meta]
                if evidence:
                    preview.extend(['Run evidence at settlement · not a live check', *evidence])
                entries.append((label, preview))
                if len(entries) >= _MAX_ROWS:
                    return rows
        if not query or exact or query in search_key('\n'.join([title, *detail])):
            rows.extend([title, *detail])
        if entries is None and len(rows) >= _MAX_ROWS:
            break
    if not records or len(rows) == 1:
        rows.append('No matching DAG records observed.')
    return rows


def _persistent(scope: _Scope, query: str) -> list[str]:
    from ..plugin_bundle.omh.persistent import Persistent, state_path

    class Snapshot(Persistent):
        def _restore(self, data: dict[str, Any]) -> None:
            # The controller's history lookup would reopen state.db and can
            # create idle WAL sidecars. Validate those refs against our narrower
            # verified lineage, then let the native reader check all other fields.
            history = data.get('history', [])
            if (not isinstance(history, list) or len(history) > 48
                    or any(not isinstance(ref, dict) or ref.get('run') not in data['runs']
                           or ref.get('session') not in scope.sessions for ref in history)):
                raise ValueError('Invalid checkpoint history')
            successors = {ref['run'] for ref in history if ref.get('strategy') in ('isolate-regression', 'change-design')}
            if any(ref.get('successor') and ref['successor'] not in successors for ref in history):
                raise ValueError('Invalid checkpoint successor')
            super()._restore({**data, 'history': []})

    path = state_path(scope.omh, scope.home, scope.sessions[0])
    if not _regular(path):
        return ['Persistent · no foreground checkpoint recorded for this session.']
    mode = Snapshot(scope.omh, scope.home, scope.sessions[0])
    # A restored controller locally holds active work. It is NOT the owner.
    saved = mode.recorded_goal()
    if not saved:
        return ['Persistent · saved objective unavailable.']
    status, data = mode.status(), mode._record
    limits = data['limits']
    rows = [f"Persistent · saved {saved[0]} · checkpoint r{data['revision']} · {status['strategy']} · not a live controller",
            f"{status['rounds']}/{status['max_rounds']} rounds · {status['progress']} · review {status['review']}",
            f"Consecutive: {data['errors']}/{limits['errors']} errors · {data['stalls']}/{limits['stalls']} stalls",
            f"Started {_when(saved[1])} · limit {limits['minutes']} min · deadline {_when(saved[1] + status['max_seconds'])}"]
    if data['code']:
        verification = 'verified at checkpoint' if data['verified'] else 'not verified at checkpoint'
        rows.append(f"Code · last write {_when(data.get('last_write'))} · {verification}")
    if data['runs']:
        rows.append('Saved DAG references · ' + ', '.join(data['runs'][-8:]))
    return rows


def _kanban_project(scope: _Scope, host: Path) -> str:
    from .session_projects import Projects, _common_root, project_of

    if scope.infer_project_from is None or not _database(host / 'projects.db'):
        return ''
    # Empty environment skips profile discovery. Read only the guarded host
    # catalog and use the session already checked in our state.db snapshot.
    catalog = Projects({})
    catalog.host = host
    visible = [p for p in catalog.all() if scope.profile in p.profiles]
    if not visible:
        return ''
    cwd, root = scope.infer_project_from
    if not scope.project:
        root = _common_root(cwd) or root
    match = project_of(visible, scope.project or None, cwd, root)
    return match.id if match and match.id.strip() else ''


def _ticket_rows(db: sqlite3.Connection, columns: set[str], project: str,
                 sessions: tuple[str, ...], search: str) -> list[sqlite3.Row]:
    """The native board has no session filter. Bind before search, summaries and LIMIT."""
    from .kanban_actions import TASK_ID
    from .kanban_query import _sort_bucket_sql

    if not {'block_kind', 'claim_lock', 'worker_pid', 'model_override', 'provider_override'} <= columns:
        raise ValueError('Incomplete native Kanban schema')
    clauses = ["status != 'archived'"]
    params = []
    if project:
        clauses.append('project_id COLLATE BINARY = ?')
        params.append(project)
    if 'session_id' in columns:
        linked = 'session_id COLLATE BINARY IN (SELECT value FROM json_each(?))'
        # A ticket with no originating session needs a matching project instead.
        clauses.append(f"({linked} OR coalesce(session_id,'') = '')" if project else linked)
        params.append(json.dumps(sessions))
    elif not project:
        raise ValueError('No ticket binding available')

    db.create_function('omh_valid_ticket', 1, lambda v: isinstance(v, str) and bool(TASK_ID.fullmatch(v)))
    clauses.append('omh_valid_ticket(id)')
    if search:
        db.create_function('omh_search_hit', -1, lambda *values: any(
            search in search_key(v) for v in values if isinstance(v, str)))
        fields = ', '.join(k for k in ('id', 'title', 'assignee', 'body', 'project_id', 'tenant') if k in columns)
        clauses.append(f'omh_search_hit({fields})')
    order = [_sort_bucket_sql('all')]
    order.extend(f'coalesce({k},0) DESC' for k in ('priority', 'created_at') if k in columns)
    optional = ', '.join(key if key in columns else f'NULL AS {key}'
                         for key in ('current_run_id', 'priority', 'created_at', 'updated_at', 'scheduled_until'))
    body = 'substr(body,1,1000)' if 'body' in columns else 'NULL'
    db.row_factory = sqlite3.Row
    return db.execute(f'''SELECT id, title, status, assignee, block_kind, claim_lock, worker_pid,
        {optional}, {body} AS body FROM tasks WHERE {' AND '.join(clauses)}
        ORDER BY {', '.join(order)}, id LIMIT ?''', (*params, _TICKET_LIMIT + 1)).fetchall()


def _kanban(scope: _Scope, query: str, *, entries: _Details | None = None) -> list[str]:
    from .bot_board import _columns
    from .kanban_actions import KanbanClient, Ticket, TicketRef, WORKER_FENCE_VARS
    from .kanban_query import load_block_reasons_sqlite, parse_timestamp, row_summary_text
    from .profile_sessions import _store

    # Only the stock shared board root of this Hermes installation. No ambient
    # home/board override, profile inventory, CLI or per-assignee store reads.
    env = {k: os.environ[k] for k in WORKER_FENCE_VARS if os.environ.get(k)}
    client = KanbanClient(dict(env, HERMES_HOME=str(scope.home), OMH_HOME=str(scope.omh)))
    _directory(client.root / 'kanban' / 'boards')
    _regular(client.root / 'kanban' / 'current')
    board = client.board(for_create=True)  # strict: a broken current board must not select default
    path = client._path(board)
    if not _database(path):
        return [f'Kanban · Hermes board {board} unavailable.']
    with _store(path.parent, filename='kanban.db') as (db, _):
        columns = _columns(db, 'tasks')
        project = _kanban_project(scope, client.home) if 'project_id' in columns else ''
        tickets = _ticket_rows(db, columns, project, scope.sessions, query.removeprefix(board + '/').strip())
        blocked = [r['id'] for r in tickets[:_TICKET_LIMIT] if r['status'] == 'blocked']
        reasons = load_block_reasons_sqlite(db, blocked) if query or entries is not None else {}
    label = f'project {_text(project)}' if project else 'paired session only'
    rows = [f'Kanban · Hermes {board} · {label} · read-only']
    for row in tickets[:_TICKET_LIMIT]:
        ticket = Ticket(TicketRef(board, row['id']), row['title'], row['status'], row['assignee'] or '',
                        row['block_kind'], bool(row['claim_lock'] or row['worker_pid'] or row['current_run_id']))
        identity = f'{board}/{ticket.ref.id}'
        line = f'{identity} · {_text(ticket.status)} · {_text(ticket.assignee) or "unassigned"}'
        if ticket.needs_you:
            line += ' · needs you'
        elif ticket.claimed:
            line += ' · claim recorded'
        if type(row['priority']) is int:
            line += f" · priority {row['priority']}"
        line += ' · ' + _text(ticket.title)
        if query or entries is not None:
            # Only the native first-line excerpt; never comments, results or locks.
            reason = reasons.get(ticket.ref.id)
            summary = _text(row_summary_text(reason, row['body'], limit=0), 180)
            if entries is not None:
                preview = [rows[0], line]
                if ticket.status == 'blocked' and ticket.block_kind:
                    preview.append('Block · ' + _text(ticket.block_kind))
                if summary:
                    preview.append(('Reason · ' if reason else 'Summary · ') + summary)
                for field, name in (('created_at', 'Created'), ('updated_at', 'Updated'), ('scheduled_until', 'Scheduled until')):
                    if timestamp := parse_timestamp(row[field]):
                        preview.append(name + ' · ' + _when(timestamp))
                entries.append((identity + ' · ' + _text(ticket.title), preview))
            if query and summary:
                line += ' · ' + summary
        rows.append(line)
    if len(tickets) > _TICKET_LIMIT:
        rows.append('Partial board · search by ticket ID or title.')
    if not tickets:
        rows.append('No matching tickets in this scope.')
    return rows


def _visible_sessions(scope: _Scope, ids: tuple[str, ...]) -> tuple[str, list[str]]:
    from .bot_board import _columns, places_visible_session

    cols = _columns(scope.db, 'sessions')
    sql = 's.id COLLATE BINARY IN (SELECT value FROM json_each(?))' + places_visible_session(cols)
    params = [json.dumps(ids)]
    for key, value in (('project_id', scope.project), ('cwd', str(scope.link.cwd))):
        if key in cols:
            sql += f" AND coalesce(s.{key}, '') IN ('', ?)"
            params.append(value)
    return sql, params


def _message_filter(scope: _Scope, cols: set[str]) -> tuple[str, list[str]]:
    """Only active, displayable records in this conversation. Never search machine prompts for notices."""
    sql, params = _visible_sessions(scope, scope.sessions)
    sql += " AND typeof(m.id)='integer'"
    if 'active' in cols:
        sql += ' AND m.active = 1'
    if '_compressed_summary' in cols:
        sql += ' AND coalesce(m._compressed_summary, 0) = 0'
    if 'display_kind' in cols:
        sql += " AND lower(trim(coalesce(m.display_kind, ''))) != 'hidden'"
    if 'display_metadata' in cols:
        sql += """ AND CASE WHEN coalesce(m.display_metadata,'') = '' THEN 1
                   WHEN json_valid(m.display_metadata) THEN coalesce(json_extract(m.display_metadata,'$.model_only'),0)=0
                   ELSE 0 END"""
    return sql, params


def _notifications(scope: _Scope) -> list[str]:
    from .bot_board import _columns

    if scope.db is None:
        return []
    cols = _columns(scope.db, 'messages')
    if 'display_kind' not in cols:
        return []
    # Hermes persists these as typed user rows. Neither the payload nor
    # display_metadata.display_text is needed to identify the event.
    kinds = {'internal_notification': 'Hermes notice', 'process_complete': 'background process finished',
             'async_delegation_complete': 'background agent work finished'}
    sql, params = _message_filter(scope, cols)
    timestamp = 'm.timestamp' if 'timestamp' in cols else 'NULL'
    messages = scope.db.execute(f'''SELECT m.id, m.display_kind, {timestamp}
        FROM messages m JOIN sessions s ON s.id COLLATE BINARY = m.session_id
        WHERE {sql} AND m.role = 'user' AND m.display_kind COLLATE BINARY IN (SELECT value FROM json_each(?))
        ORDER BY m.id DESC LIMIT 50''', (*params, json.dumps(list(kinds))))
    return [f'Notification #{mid} · {kinds[kind]} · {_when(at)}' for mid, kind, at in messages]


def _deliveries(scope: _Scope) -> list[str]:
    from .places_store import read_inbox_sqlite

    if scope.db is None:
        return ['Cron deliveries · local state unavailable.']
    inbox = read_inbox_sqlite(scope.home, profile=scope.profile)
    if inbox.source_state.status != 'ok':
        return ['Cron deliveries · local state unavailable.']
    sql, params = _visible_sessions(scope, tuple(item.session_id for item in inbox.items))
    visible = {r[0] for r in scope.db.execute('SELECT s.id FROM sessions s WHERE ' + sql, params)}
    rows = []
    for item in inbox.items:
        if item.session_id in visible:
            status = 'unread' if item.unread else 'read'
            if item.running:
                status += ' · recorded running'
            rows.append(f'{status} · {_text(item.job_name)} · {_text(item.job_id)} · {_when(item.delivered_at)}')
    return rows


def _questions(scope: _Scope) -> list[str]:
    from .agent_sync import projection

    saved = _shared(scope)
    # Same inputs as the shared workspace's unresolved questions, not a
    # transcript scan. Never mistake these for live prompts or approval gates.
    data = projection({k: saved[k] for k in ('handoff', 'tasks', 'plan') if k in saved})
    handoff = data.get('handoff', {})
    by = handoff.get('by') or 'author unknown'
    revision = f"paired r{saved['revision']}"
    rows = []
    if decision := handoff.get('decisions'):
        rows.append(f'Decisions · {revision} · {by} · {_text(decision, 240)}')
    notes = [(f'{by} · {key}', handoff.get(key, '')) for key in ('blocker', 'next', 'summary')]
    for name, items in (('Task', data.get('tasks', [])), ('Step', data.get('plan', {}).get('steps', []))):
        notes.extend((f'{name} {index} blocked', item.get('note', ''))
                     for index, item in enumerate(items, 1) if item.get('status') == 'blocked')
    for source, note in notes:
        if '?' in note or '？' in note:
            rows.append(f'Saved question · {revision} · {source} · {_text(note, 220)}')
    return rows


def _inbox(scope: _Scope, query: str) -> list[str]:
    rows = ['Inbox · saved pair and profile cron deliveries · local read-only snapshot']
    for name, read in (('Paired notes', _questions), ('Notifications', _notifications), ('Cron deliveries', _deliveries)):
        try:
            rows.extend(read(scope))
        except _READ_ERRORS:
            rows.append(f'{name} · source unavailable.')
    return rows if len(rows) > 1 else [rows[0], 'No matching records observed.']


def _watches(scope: _Scope, query: str) -> list[str]:
    from ..maintenance import cron_proof as cron, watch_view as watch
    from . import places_store as places

    # The general watch collector discovers other profiles and reads output
    # paths. Only the selected profile's fixed schedule and ledger are in scope.
    path = scope.home / 'cron' / 'jobs.json'
    if not _regular(path):
        return ['Watches · no profile schedule recorded.']
    jobs, error = cron._read_jobs_json(path)
    if error:
        raise ValueError('Unreadable schedule')
    rows = ['Watches · saved profile schedules and recent ledger · not live monitor or delivery proof']
    latest = {}
    incidents: dict[str, list[dict[str, str]]] = {}
    if _database(path.with_name('executions.db')):
        runs, a = places.read_cron_executions(scope.home, profile=scope.profile)
        issues, b = places.read_cron_incidents(scope.home, profile=scope.profile)
        if a.status != 'ok' or b.status not in ('absent', 'ok'):
            rows.append('Recent ledger incomplete · some health records unavailable.')
        for run in runs:
            latest.setdefault(run.job_id, run)
        for issue in issues:
            incidents.setdefault(issue.job_id, []).append({'state': issue.state, 'failure_type': issue.failure_type})
    else:
        rows.append('Execution ledger unavailable · schedule records only.')
    for job in jobs[:1000]:
        jid = cron._valid_job_id(job.get('id'))
        if (not jid or job.get('profile') not in (None, '', scope.profile)
                or job.get('project_id') not in (None, '', scope.project)
                or job.get('session_id') not in (None, '', *scope.sessions)
                or any(job.get(k) not in (None, '', str(scope.link.cwd)) for k in ('cwd', 'workdir', 'workspace_root'))):
            continue
        newest = latest.get(jid)
        execution = {'status': newest.status, 'delivery_outcome': newest.delivery_outcome} if newest else None
        delivery = cron._resolve_delivery_state(job, execution, {}, {})
        health = cron._classify_health_state(job, [execution] if execution else [], incidents.get(jid, []), None,
                                             delivery, cron._extract_retry_pending(job))
        status = newest.status if newest else _text(job.get('last_status'), 32).lower()
        label = watch.CONSUMER_HEALTH_LABELS.get(health, watch.NEVER_RAN_SUBTEXT)
        if health == 'healthy_quiet' and status not in watch._OK_STATUSES:
            label = 'Health unknown'
        schedule = watch.schedule_words(cron._schedule_display(job)) or 'schedule unknown'
        fields = [_text(jid), _text(job.get('name'), 64), label, _text(schedule, 80)]
        last = (newest.ended_at or newest.started_at) if newest else job.get('last_run_at')
        if status or last:
            fields.append(f'last {_text(status, 32) or "unknown"} · {_when(last)}')
        if job.get('next_run_at'):
            fields.append('next ' + _when(job['next_run_at']))
        rows.append(' · '.join(filter(None, fields)))
    if len(jobs) > 1000:
        rows.append('Partial schedule · job scan limit reached.')
    return rows if len(rows) > 1 else [rows[0], 'No matching watches recorded.']


def _signals(scope: _Scope, query: str) -> list[str]:
    from . import places_store as places
    from .places_initiatives import active_initiatives, project_initiatives

    # read_signals_local also runs the all-profiles watch collector. Compose
    # only the selected profile's cron sources through the same card projector.
    _database(scope.home / 'cron' / 'executions.db')
    _regular(scope.home / 'cron' / 'jobs.json')
    _regular(scope.home / 'cron' / 'suggestions.json')
    incidents, a = places.read_cron_incidents(scope.home, profile=scope.profile)
    executions, b = places.read_cron_executions(scope.home, profile=scope.profile)
    suggestions, c = places.read_cron_suggestions(scope.home, profile=scope.profile)
    dropped = places._dropped_job_ids(scope.home, [r.job_id for r in (*incidents, *executions)])
    local = places.SignalsProjection(incidents=tuple(r for r in incidents if r.job_id not in dropped),
                                     executions=tuple(r for r in executions if r.job_id not in dropped),
                                     suggestions=suggestions, profile=scope.profile)
    rows = ['Signals · profile cron incidents, failures and suggestions · local records']
    for card in active_initiatives(project_initiatives(local, profile=scope.profile)):
        rows.append(f'{_text(card.title)} · {_text(card.attribution)}')
    missing = [s.source for s in (a, b, c) if s.status != 'ok']
    if missing:
        rows.append('Unavailable: ' + ', '.join(missing))
    return rows if len(rows) > 1 else [rows[0], 'No active signals recorded.']


def _media_name(ref: str) -> str:
    from .agent_sync import _filename

    # MEDIA records can come from a different OS. Strip both path syntaxes
    # and URL parameters lexically; a reference is never a path to inspect.
    path = ref.partition('?')[0].partition('#')[0].replace('\\', '/')
    if len(ref) >= 260 or not _filename(path) or (':' in path and path[1:3] != ':/'):
        return ''
    name = path.rpartition('/')[2]
    return _text(name) if name not in ('.', '..') else ''


def _artifacts(scope: _Scope, query: str, *, entries: _Details | None = None) -> list[str]:
    from .bot_board import _columns
    from .places_store import MAX_TRANSCRIPT_MESSAGES_SCAN, _extract_media_refs

    # The general Places reader scans *all* chats and opens attachment files.
    # Apply ownership in SQL, then use its inert MEDIA parser on bounded text.
    db = scope.db
    if db is None:
        return ['Artifacts · session store unavailable.']
    cols = _columns(db, 'messages')
    visible, params = _message_filter(scope, cols)
    if 'display_kind' in cols:
        visible += " AND (m.role != 'user' OR coalesce(m.display_kind,'') IN ('','steer'))"
    tool = 'm.tool_name' if 'tool_name' in cols else 'NULL'
    timestamp = 'm.timestamp' if 'timestamp' in cols else 'NULL'
    messages = db.execute(f'''SELECT m.id, m.session_id, m.role, {tool}, {timestamp}, length(CAST(m.content AS BLOB)),
        CASE WHEN m.content LIKE '%MEDIA:%' THEN substr(m.content,1,16384) END
        FROM messages m JOIN sessions s ON s.id COLLATE BINARY = m.session_id
        WHERE {visible} AND m.role IN ('assistant','user','tool')
        AND (m.role='tool' OR m.content LIKE '%MEDIA:%') ORDER BY m.id DESC LIMIT ?''',
        (*params, MAX_TRANSCRIPT_MESSAGES_SCAN))
    rows = ['Artifacts · recent session references only · files not opened or verified']
    for mid, sid, role, name, at, size, media in messages:
        source = f'Saved {role} message #{mid} · {_when(at)}'
        if isinstance(media, str):
            for ref in _extract_media_refs(media)[:8]:
                if not (filename := _media_name(ref)):
                    continue
                rows.append(f'Media #{mid} · {filename}')
                if entries is not None:
                    label = f'Media #{mid}@{_tag(sid, ref)} · {filename}'
                    entries.append((label, [rows[0], source, 'MEDIA: ' + filename]))
        if role == 'tool':
            tool_name = _text(name) or 'tool'
            rows.append(f'Tool output #{mid} · {tool_name}')
            if entries is not None:
                label = f'Tool output #{mid}@{_tag(sid)} · {tool_name}'
                length = f'{size} bytes' if type(size) is int else 'size unknown'
                entries.append((label, [rows[0], source, f'{tool_name} · {length} · tool body withheld']))
        if entries is not None and len(entries) >= _MAX_ROWS:
            break
    return rows if len(rows) > 1 else [rows[0], 'No recent artifacts recorded.']


def _bots(scope: _Scope, query: str) -> list[str]:
    from .bot_board import GATEWAY_STATE_FILE, read_gateway

    if not _regular(scope.home / GATEWAY_STATE_FILE):
        return ['Bots · profile gateway record unavailable.']
    gateway = read_gateway(scope.home)
    if gateway.elsewhere or gateway.problem:
        return ['Bots · profile gateway record unavailable.']
    status = 'live process' if gateway.live else 'stale record'
    rows = [f'Bots · profile gateway · {status} · {_text(gateway.state)} · {_when(gateway.updated)}']
    for platform in gateway.platforms:
        freshness = 'current' if platform.current else 'stale'
        rows.append(f'{_text(platform.name)} · {_text(platform.state)} · {freshness}')
    return rows


def _shared(scope: _Scope) -> dict[str, Any]:
    from ..mcp.agent_work import Board

    # agent_work.pair_key's wire format, using the already verified root.
    # Its path-based lineage lookup would reopen state.db without immutable=1.
    identity = [scope.link.scope, scope.sessions[-1], scope.link.agy]
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    _directory(scope.omh / 'tui' / 'agent-sync')
    board = Board(scope.link.paths, key, 'hermes')
    _regular_leaf(board.path)
    return board.call('omh_handoff_read', {})


def _checkpoint(scope: _Scope, query: str) -> list[str]:
    from ..mcp.agent_work import ACTORS

    data = _shared(scope)
    rows = [f"Workspace · shared checkpoint r{data['revision']} · not live Git or test evidence"]
    for actor in ACTORS:
        saved = data.get(actor, {})
        branch = _text(saved.get('branch')) or 'not recorded'
        rows.append(f'{actor.title()} branch · {branch}')
    handoff = data.get('handoff', {})
    for field in ('decisions', 'blocker', 'next'):
        if value := _text(handoff.get(field), 240):
            rows.append(f"{field.title()} ({_text(handoff.get('by'))}) · {value}")
    return rows


_READERS = dict(agents=_agents, dag=_dag, kanban=_kanban, persistent=_persistent, inbox=_inbox,
                watches=_watches, signals=_signals, artifacts=_artifacts, bots=_bots, workspace=_checkpoint)
_GROUPS = {'places': ('signals', 'inbox', 'watches', 'artifacts', 'kanban', 'bots'),
           'workspace': ('workspace', 'agents', 'dag', 'persistent', 'kanban', 'artifacts')}


def details(link: Link, kind: str) -> list[tuple[str, list[str]]]:
    """One selection snapshot. The leading identity, never row position, distinguishes like-named items."""
    try:
        reader = {'dag': _dag, 'kanban': _kanban, 'artifacts': _artifacts}.get(kind)
        if reader is None:
            return []
        entries: _Details = []
        with ExitStack() as stack:
            reader(_scope(link, stack), '', entries=entries)
        result = []
        seen = set()
        for label, rows in entries[:_MAX_ROWS]:
            name = _text(label, _MAX_CHARS)
            if not name or name in ('[redacted]', '[omitted]'):
                continue
            if name in seen:
                return []  # ambiguous selection on a damaged store
            seen.add(name)
            result.append((name, [_text(row, _MAX_CHARS) or 'Unavailable' for row in rows[:_MAX_ROWS]]))
        return result
    except _READ_ERRORS:
        return []


def observe(link: Link, page: str, query: str = '') -> list[str]:
    """One fresh, bounded local snapshot. A query is a filter, never a path or action."""
    try:
        if page not in _READERS and page not in _GROUPS:
            return ['Dashboard unavailable · unknown page.']
        with ExitStack() as stack:
            scope = _scope(link, stack)
            needle = search_key(query[:160].strip())
            rows = [f'{page.title()} · {_text(scope.profile)} · {_text(link.cwd.name)} · read-only']
            for name in _GROUPS.get(page, (page,)):
                try:
                    part = _READERS[name](scope, needle)
                    if needle and name not in ('dag', 'kanban') and needle not in search_key(part[0]):
                        matches = [r for r in part[1:] if needle in search_key(r)]
                        part = [part[0], *(matches or ['No matching rows.'])]
                    if page in _GROUPS and len(part) > 10:
                        part = [*part[:10], f'More in /{name}.']
                    rows.extend(part)
                except _READ_ERRORS:
                    rows.append(f'{name.title()} · source unavailable.')
            if len(rows) > _MAX_ROWS:
                rows[_MAX_ROWS - 1:] = ['More records omitted · narrow the search.']
            return [_text(row, _MAX_CHARS) or 'Unavailable' for row in rows]
    except _READ_ERRORS:
        return ['Dashboard unavailable · check the confirmed sync pair and local session.']
