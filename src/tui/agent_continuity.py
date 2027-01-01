"""Read-only continuity pickers. The owning runtime checks its active Sync before and after each read.

A link identifies the workspace, not a grant. Never discover a visit by scanning
other owners' capabilities, open a session, or acknowledge shared work here.
"""
from __future__ import annotations

from contextlib import ExitStack
from itertools import islice
from pathlib import Path

from ..mcp.agent_work import ACTORS, Board, Record, directory, pair_key, read_private
from ..plugin_bundle.omh import live_session
from .agent_observe import _READ_ERRORS, _scope
from .agent_switch import Link, _END, _Hidden, _START, _draft, _hermes_id, _saved_metadata
from .agent_sync import _filename, _text, projection
from .antigravity_accounts import MAIN, valid_name
from .antigravity_browse import _messages
from .antigravity_events import display_text
from .antigravity_media import _safe_name
from .antigravity_session import Session
from .bot_board import _columns
from .transcript import UserBlock

_EVENTS = {
    'switch': 'Switched agents',
    'hermes': 'Switched to Hermes',
    'antigravity': 'Switched to Antigravity',
    'fork': 'Forked conversation',
    'fork requested': 'Fork requested',
}


def record(link: Link, event: str) -> None:
    """Remember a fixed switch/fork label, never an event payload, transcript or fork prompt."""
    if not isinstance(event, str) or len(event) > 40:
        return
    label = _EVENTS.get(event.casefold()) or next((s for s in _EVENTS.values() if s.casefold() == event.casefold()), '')
    if label:
        link._events = (*link._events[-23:], (link.draft_key, label))


def _binding(link: Link) -> str:
    if (link.sync is not True or link.detached or link.unlinked or link.pending_pair or not valid_name(link.account)
            or not link.cwd.is_absolute() or not _hermes_id(link.hermes) or not link.agy):
        raise ValueError('No confirmed pair')
    key = pair_key(link.paths, link.scope, link.hermes, link.agy)
    try:
        state = read_private(directory(link.paths) / (key + '.pause'))
    except FileNotFoundError:
        return key
    if (state.get('schema') != 'agent_pause/v1' or state.get('key') != key or state.get('paused') is not False
            or type(state.get('epoch')) is not int or state['epoch'] < 1):
        raise ValueError('Sync unavailable')
    return key


def pairs(link: Link) -> list[tuple[str, str, str]]:
    """Newest links first. Only the visible Hermes destination of each winning local binding."""
    try:
        with ExitStack() as stack:
            db = _scope(link, stack).db
            if db is None:
                return []
            key = _binding(link)
            index = link.pairs()
            columns = _columns(db, 'sessions')
            select = live_session._lineage_select(db)
            rows = []
            for sid, agy in reversed(index.items()):
                try:
                    chat = _saved_metadata(db, sid, columns)
                except _Hidden:
                    continue
                if (not chat or not _hermes_id(chat.id) or Path(chat.folder) != link.cwd or chat.latest(index) != agy
                        or _excerpt(chat.id) != chat.id or _excerpt(agy) != agy):
                    continue
                if sid != chat.id:
                    # The resume conversation can include stale siblings; only a
                    # verified ancestor can own Sync for the new destination.
                    ancestors: list[str] = []
                    if select:
                        live_session._walk_back(db, select, chat.id, ancestors)
                    if sid not in ancestors:
                        continue
                prefix = 'Current · ' if link.agy == agy else ''
                rows.append((f'{prefix}Hermes {chat.id} ↔ Antigravity {agy}', chat.id, agy))
            # Order matters for conversations with a binding on more than one segment.
            if key == _binding(link) and tuple(index.items()) == tuple(link.pairs().items()):
                return rows
    except _READ_ERRORS:
        pass
    return []


def _checkpoint(link: Link) -> tuple[Record, Record]:
    # Use the dashboard's profile, session visibility and directory checks. A
    # board snapshot is actor-neutral: no delta, memory lookup or watermark.
    with ExitStack() as stack:
        _scope(link, stack)
        key = _binding(link)
        row = Board(link.paths, key, 'hermes')._load()
        if row['revision'] >= 2**53 or not all(row['versions'].values()) or key != _binding(link):
            raise ValueError('Invalid shared checkpoint')
        return row, projection(row['data'])


def _excerpt(value: object, limit: int = 240) -> str:
    # Check for sensitive material before clipping the visible label. Collapse
    # line breaks so quoted text cannot forge another row or a handoff footer.
    text = _text(display_text(value, 8192, lines=True), 8192)
    if not text.isprintable() or text == '[redacted]':
        return ''
    return text if len(text) <= limit else text[:limit - 1] + '…'


def timeline(link: Link) -> list[str]:
    """The board retains only each section's latest revision, not a turn-by-turn log."""
    try:
        row, data = _checkpoint(link)
        lines = ['Shared timeline · latest saved revision per section, not a full history or execution proof.']
        for name, revision in sorted(row['versions'].items(), key=lambda pair: pair[1]):
            if name not in data:
                continue
            section = data[name]
            prefix = f'r{revision} · '
            if name in ACTORS:
                goal = _excerpt(section.get('goal'))
                branch = _excerpt(section.get('branch'))
                detail = goal or (f'branch {branch}' if branch else '')
                lines.append(prefix + name.title() + ' checkpoint' + (f' · {detail}' if detail else ''))
                reply = next((m['excerpt'] for m in reversed(section.get('recent', [])) if m['role'] == 'agent'), '')
                if value := _excerpt(reply):
                    lines.append(f'  Last saved {name.title()} reply · {value}')
            elif name == 'plan' and (goal := _excerpt(section.get('goal'))):
                lines.append(prefix + 'Shared plan · ' + goal)
            elif name == 'tasks' and section:
                done = sum(t['status'] == 'done' for t in section)
                lines.append(prefix + f'Shared tasks · {len(section)} listed · {done} done · {len(section) - done} outstanding')
            elif name == 'handoff':
                author = section.get('by')
                source = author.title() + ' ' if author in ACTORS else ''
                for field, label in (('summary', 'handoff'), ('decisions', 'decisions'), ('blocker', 'blocker'),
                                     ('next', 'next step')):
                    if value := _excerpt(section.get(field)):
                        lines.append(f'{prefix}{source}{label} · {value}')
        if len(lines) == 1:
            lines.append('No shared checkpoints to show.')
        for actor, through in row['seen'].items():
            if through:
                lines.append(f'{actor.title()} acknowledged through r{through}.')
        current = link.draft_key
        lines.extend('This visit · ' + label for key, label in link._events if key == current)
        return lines
    except _READ_ERRORS:
        return ['Timeline unavailable. Check the active Sync pair.']


def _files(data: Record) -> list[str]:
    """Only exact, visible relative names in the confirmed pair's changed-file snapshots."""
    paths = {}
    for actor in ACTORS:
        files = data.get(actor, {}).get('changed_files')
        if not isinstance(files, list):
            continue
        for name in files[:16]:
            if (isinstance(name, str) and 0 < len(name) < 160 and name == _filename(name)
                    and not name.startswith('~') and all(_safe_name(part) for part in name.split('/'))):
                paths[name] = None
    return list(paths)


def choices(link: Link, chat: Session) -> list[tuple[str, str]]:
    """Return menu labels and individual editable quotations, never attachments or actions."""
    rows: list[tuple[str, str]] = []

    def add(label: str, value: object, *, user: bool = False) -> None:
        if not (text := _excerpt(value, 2200)):
            return
        source = 'Antigravity' if user else label
        draft = _draft(source, [('user' if user else 'assistant', text)])
        if draft:
            rows.append((f'{label} · {_excerpt(text, 120)}', draft))

    try:
        if (not chat.session_id or chat.session_id != link.agy or chat._closed
                or (chat.named_account or MAIN) != link.account or Path(chat.transcript.cwd) != link.cwd):
            return []
        row, data = _checkpoint(link)
        # Use /history's settled dialogue projection, excluding the incoming
        # quote even when a previously submitted handoff reappears in history.
        for message in islice(_messages(chat.transcript), 16):
            user = isinstance(message, UserBlock)
            text = message.text
            if text.lstrip().startswith(_START):
                text = text.rpartition(_END)[2]
            add('User' if user else 'Antigravity', text, user=user)
        for name in _files(row['data']):
            add('File reference only', name)
        for i, step in enumerate(chat.plan[:20], 1):
            add(f'Antigravity step {i}', step)
        for i, step in enumerate(data.get('plan', {}).get('steps', [])[:20], 1):
            add(f'Shared step {i}', step.get('title'))
        add('Shared decision', data.get('handoff', {}).get('decisions'))
        return rows
    except _READ_ERRORS:
        return []
