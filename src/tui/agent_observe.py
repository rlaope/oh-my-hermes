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
    # Some native readers reject links only on the leaf. Check ancestors too.
    if not path.is_absolute() or path.resolve() != path:
        raise ValueError('Untrusted directory')


def _regular(path: Path) -> bool:
    _directory(path.parent)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError('Not a regular file')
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
    pairs = link.pairs()
    if link.agy not in pairs.values():
        raise ValueError('Not paired here')
    db = None
    project = ''
    infer_project_from = None
    earlier: list[str] = []
    if _regular(home / 'state.db'):
        # Use the picker's immutable-idle / existing-WAL transaction even for
        # lineage. Plain mode=ro can *create* WAL sidecars on an idle database.
        db, _ = stack.enter_context(_store(home))
        cols = _columns(db, 'sessions')
        fields = ', '.join('s.' + k if k in cols else 'NULL' for k in ('source', 'cwd', 'project_id', 'git_repo_root'))
        row = db.execute(f'SELECT {fields} FROM sessions s WHERE s.id = ?' + visible_session(cols), (sid,)).fetchone()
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


def _dag(scope: _Scope, query: str) -> list[str]:
    from ..plugin_bundle.omh import dag_run as dag, delegation_graph as graph

    ledgers = _ledgers(scope)
    records = []
    partial = len(scope.sessions) > 8
    for sid in scope.sessions[:8]:
        _directory(dag.session_dir(scope.omh, sid))
        runs, error, cut, unreadable = graph._read_segment_runs_checked(scope.omh, sid, limit=16)
        partial |= bool(error or cut or unreadable)
        records.extend(record for record, _ in runs if not record.get('workspace_root')
                       or record['workspace_root'] == str(scope.link.cwd))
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
        for node in dag.node_rows(record, derived, now):
            line = f"{node['id']} · {node['state']} · {_text(node['label'])} · attempt count {node['attempts']}"
            if node['depends_on']:
                line += ' · depends on ' + ', '.join(node['depends_on'])
            if node.get('held_by'):
                line += ' · held by ' + ', '.join(node['held_by'])
            if node.get('handoff_checked') is False:
                line += ' · handoff not checked'
            if node.get('reason'):
                line += ' · ' + _text(node['reason'])
            detail.append(line)
        if not query or exact or query in search_key('\n'.join([title, *detail])):
            rows.extend([title, *detail])
        if len(rows) >= _MAX_ROWS:
            break
    if not records or len(rows) == 1:
        rows.append('No matching DAG records observed.')
    return rows


def _persistent(scope: _Scope, query: str) -> list[str]:
    from ..plugin_bundle.omh.persistent import Persistent, state_path

    path = state_path(scope.omh, scope.home, scope.sessions[0])
    if not _regular(path):
        return ['Persistent · no foreground checkpoint recorded for this session.']
    mode = Persistent(scope.omh, scope.home, scope.sessions[0])
    status = mode.status()
    # A restored controller locally holds active work. It is NOT the owner.
    saved = mode.recorded_goal()
    if not saved:
        return ['Persistent · saved objective unavailable.']
    return [f"Persistent · saved {saved[0]} · {status['strategy']} · not a live controller",
            f"{status['rounds']}/{status['max_rounds']} rounds · {status['progress']} · review {status['review']}",
            f"Started {_when(saved[1])} · limit {status['max_seconds'] // 60} min"]


def _kanban_project(scope: _Scope, host: Path) -> str:
    from .session_projects import Projects, _common_root, project_of

    if scope.infer_project_from is None or not _regular(host / 'projects.db'):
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
    run = 'current_run_id' if 'current_run_id' in columns else 'NULL'
    body = 'substr(body,1,1000)' if 'body' in columns else 'NULL'
    db.row_factory = sqlite3.Row
    return db.execute(f'''SELECT id, title, status, assignee, block_kind, claim_lock, worker_pid,
        {run} AS current_run_id, {body} AS body FROM tasks WHERE {' AND '.join(clauses)}
        ORDER BY {', '.join(order)}, id LIMIT ?''', (*params, _TICKET_LIMIT + 1)).fetchall()


def _kanban(scope: _Scope, query: str) -> list[str]:
    from .bot_board import _columns
    from .kanban_actions import KanbanClient, Ticket, TicketRef, WORKER_FENCE_VARS
    from .kanban_query import load_block_reasons_sqlite, row_summary_text
    from .profile_sessions import _store

    # Only the stock shared board root of this Hermes installation. No ambient
    # home/board override, profile inventory, CLI or per-assignee store reads.
    env = {k: os.environ[k] for k in WORKER_FENCE_VARS if os.environ.get(k)}
    client = KanbanClient(dict(env, HERMES_HOME=str(scope.home), OMH_HOME=str(scope.omh)))
    _directory(client.root / 'kanban' / 'boards')
    board = client.board(for_create=True)  # strict: a broken current board must not select default
    path = client._path(board)
    if not _regular(path):
        return [f'Kanban · Hermes board {board} unavailable.']
    with _store(path.parent, filename='kanban.db') as (db, _):
        columns = _columns(db, 'tasks')
        project = _kanban_project(scope, client.home) if 'project_id' in columns else ''
        tickets = _ticket_rows(db, columns, project, scope.sessions, query.removeprefix(board + '/').strip())
        blocked = [r['id'] for r in tickets[:_TICKET_LIMIT] if r['status'] == 'blocked']
        reasons = load_block_reasons_sqlite(db, blocked) if query else {}
    label = f'project {_text(project)}' if project else 'paired session only'
    rows = [f'Kanban · Hermes {board} · {label} · read-only']
    for row in tickets[:_TICKET_LIMIT]:
        ticket = Ticket(TicketRef(board, row['id']), row['title'], row['status'], row['assignee'] or '',
                        row['block_kind'], bool(row['claim_lock'] or row['worker_pid'] or row['current_run_id']))
        line = f'{board}/{ticket.ref.id} · {ticket.status} · {_text(ticket.assignee) or "unassigned"}'
        if ticket.needs_you:
            line += ' · needs you'
        line += ' · ' + _text(ticket.title)
        if query and (summary := row_summary_text(reasons.get(ticket.ref.id), row['body'])):
            line += ' · ' + _text(summary)
        rows.append(line)
    if len(tickets) > _TICKET_LIMIT:
        rows.append('Partial board · search by ticket ID or title.')
    if not tickets:
        rows.append('No matching tickets in this scope.')
    return rows


def _inbox(scope: _Scope, query: str) -> list[str]:
    from .bot_board import _columns, places_visible_session
    from .places_store import read_inbox_sqlite

    if scope.db is None:
        return ['Inbox · local state unavailable.']
    inbox = read_inbox_sqlite(scope.home, profile=scope.profile)
    if inbox.source_state.status != 'ok':
        return ['Inbox · local state unavailable.']
    cols = _columns(scope.db, 'sessions')
    sql = 'SELECT s.id FROM sessions s WHERE s.id IN (SELECT value FROM json_each(?))' + places_visible_session(cols)
    params = [json.dumps([item.session_id for item in inbox.items])]
    for key, value in (('project_id', scope.project), ('cwd', str(scope.link.cwd))):
        if key in cols:
            sql += f" AND coalesce(s.{key}, '') IN ('', ?)"
            params.append(value)
    visible = {r[0] for r in scope.db.execute(sql, params)}
    rows = ['Inbox · profile cron deliveries · local read-only snapshot']
    for item in inbox.items:
        if item.session_id in visible:
            status = 'unread' if item.unread else 'read'
            if item.running:
                status += ' · recorded running'
            rows.append(f'{status} · {_text(item.job_name)} · {_text(item.job_id)} · {_when(item.delivered_at)}')
    return rows if len(rows) > 1 else [rows[0], 'No matching deliveries recorded.']


def _signals(scope: _Scope, query: str) -> list[str]:
    from . import places_store as places
    from .places_initiatives import active_initiatives, project_initiatives

    # read_signals_local also runs the all-profiles watch collector. Compose
    # only the selected profile's cron sources through the same card projector.
    _directory(scope.home / 'cron')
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


def _artifacts(scope: _Scope, query: str) -> list[str]:
    from .bot_board import _columns, places_visible_session
    from .places_store import MAX_TRANSCRIPT_MESSAGES_SCAN, _extract_media_refs

    # The general Places reader scans *all* chats and opens attachment files.
    # Apply ownership in SQL, then use its inert MEDIA parser on bounded text.
    db = scope.db
    if db is None:
        return ['Artifacts · session store unavailable.']
    cols = _columns(db, 'messages')
    active = ' AND m.active = 1' if 'active' in cols else ''
    tool = 'm.tool_name' if 'tool_name' in cols else 'NULL'
    visible = places_visible_session(_columns(db, 'sessions'))
    messages = db.execute(f'''SELECT m.id, m.role, {tool},
        CASE WHEN m.content LIKE '%MEDIA:%' THEN substr(m.content,1,16384) END
        FROM messages m JOIN sessions s ON s.id=m.session_id
        WHERE m.session_id IN (SELECT value FROM json_each(?)) {visible} {active}
        AND (m.role='tool' OR m.content LIKE '%MEDIA:%') ORDER BY m.id DESC LIMIT ?''',
        (json.dumps(scope.sessions), MAX_TRANSCRIPT_MESSAGES_SCAN))
    rows = ['Artifacts · recent session references only · files not opened or verified']
    for mid, role, name, media in messages:
        if isinstance(media, str):
            for ref in _extract_media_refs(media)[:8]:
                rows.append(f'Media #{mid} · ' + _text(Path(ref).name))
        if role == 'tool':
            rows.append(f'Tool output #{mid} · ' + (_text(name) or 'tool'))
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


def _checkpoint(scope: _Scope, query: str) -> list[str]:
    from ..mcp.agent_work import ACTORS, Board

    # agent_work.pair_key's wire format, using the already verified root.
    # Its path-based lineage lookup would reopen state.db without immutable=1.
    identity = [scope.link.scope, scope.sessions[-1], scope.link.agy]
    key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    data = Board(scope.link.paths, key, 'hermes').call('omh_handoff_read', {})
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
                signals=_signals, artifacts=_artifacts, bots=_bots, workspace=_checkpoint)
_GROUPS = {'places': ('signals', 'inbox', 'artifacts', 'kanban', 'bots'),
           'workspace': ('workspace', 'agents', 'dag', 'persistent', 'kanban', 'artifacts')}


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
