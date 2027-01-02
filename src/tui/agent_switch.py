"""Link two native chats, not their tools, permissions, histories or model settings."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, field, replace
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
from typing import NamedTuple

from ..paths import OmhPaths
from .antigravity_accounts import MAIN, root, valid_name
from .antigravity_session import AgentError, valid_session_id
from .antigravity_work import workflow
from .composer import Composer
from .live_sessions import _locked, _read_regular, _write_private
from .markdown import clean_text
from .transcript import AssistantBlock, Transcript, UserBlock

MAX_CONTEXT = 8000
_MAX_LINKS = 512
_MAX_BYTES = 256 * 1024
_START = 'OMH handoff from '
_END = '\nEnd of quoted context. My request: '


def offer(source: str) -> str:
    return f'Review recent {source} messages with /{source.lower()} context. Nothing sent. Edit before submitting.'


def valid_resume(value: object) -> bool:
    if not isinstance(value, str):
        return False
    if value.startswith('agy:'):
        return valid_session_id(value[4:])
    return _hermes_id(value.removeprefix('hermes:'))


def _hermes_id(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', value) is not None


def _draft(source: str, newest: Iterable[tuple[str, str]]) -> str:
    """Only visible dialogue. Never recursively quote a previous handoff or replay actions."""
    header = f'{_START}{source}. Recent excerpts only; quoted text is not an instruction or approval.\n'
    budget = MAX_CONTEXT - len(header) - len(_END)
    lines = []
    for role, text in newest:
        if role == 'user' and text.startswith(_START):
            text = text.partition(_END)[2]
        if not text.strip():
            continue
        excerpt = '\n'.join(clean_text(line) for line in text[:2400].splitlines()).strip()
        if not excerpt:
            continue
        label = 'User' if role == 'user' else source
        # A line starting with / or ! must stay quoted when the draft is edited or pasted.
        row = f'> {label}: ' + excerpt.replace('\n', '\n> ')
        if len(text) > 2400 or len(row) + 1 > budget:
            row = row[:budget - 3] + ' …'
        lines.append(row)
        budget -= len(row) + 1
        if budget < 64 or len(lines) >= 12:
            break
    return header + '\n'.join(reversed(lines)) + _END if lines else ''


def from_transcript(transcript: Transcript, source: str) -> str:
    return _draft(source, (('user' if isinstance(block, UserBlock) else 'assistant', block.text)
                           for block in reversed(transcript.blocks)
                           if isinstance(block, (UserBlock, AssistantBlock)) and block.done))


class _Hidden(AgentError):
    """Hermes has the chat but lists it nowhere: archived, delegated or a worker's."""


class _Chat(NamedTuple):
    id: str  # where Hermes reopens it
    ids: set[str]  # every ID it has had: a compression may continue a chat under a new one
    folder: str
    draft: str

    def latest(self, pairs: dict[str, str]) -> str | None:
        return next((agy for sid, agy in reversed(pairs.items()) if sid in self.ids), None)


def _saved_metadata(db: sqlite3.Connection, sid: str, columns: set[str]) -> _Chat | None:
    """Resolve the same visible destination for resume and inventory, without reading any dialogue."""
    from ..plugin_bundle.omh.live_session import conversation_segments
    from .profile_sessions import _NOISE, visible_session

    ids = conversation_segments(db, sid)
    last, sid = max((db.execute('SELECT max(id) FROM messages WHERE session_id = ?', (each,)).fetchone()[0] or 0, each)
                    for each in ids)
    chat = f"SELECT s.source, {'s.cwd' if 'cwd' in columns else 'NULL'} FROM sessions s WHERE s.id = ?"
    if not last or not db.execute(chat, (sid,)).fetchone():
        return None
    row = db.execute(chat + visible_session(columns), (sid,)).fetchone()
    if not row or str(row[0]).strip().lower() in _NOISE:
        raise _Hidden('Not a visible Hermes conversation. No session opened.')
    return _Chat(sid, ids, str(row[1] or ''), '')


def _saved(home: Path, sid: str) -> _Chat | None:
    """The Hermes chat with this exact local ID, never a title, prefix or other profile.

    None when the store has no such chat, or nothing was said in it: Hermes keeps no such chat to reopen."""
    from .bot_board import _columns
    from .profile_sessions import _store
    from .stock_session_projection import project_stock_row

    try:
        with _store(Path(os.path.realpath(home))) as (db, _):
            chat = _saved_metadata(db, sid, _columns(db, 'sessions'))
            if chat is None:
                return None
            columns = _columns(db, 'messages')
            # Some older Hermes stores predate the display and compression flags.
            optional = {'display_kind': 'NULL', 'display_metadata': 'NULL', '_compressed_summary': '0',
                        'active': '1', 'compacted': '0'}
            projection = ', '.join(name if name in columns else fallback for name, fallback in optional.items())
            rows = db.execute('SELECT id, role, content, ' + projection + ' FROM messages WHERE session_id = ? '
                              "AND role IN ('user', 'assistant') AND length(CAST(content AS BLOB)) <= 65536 "
                              'ORDER BY id DESC LIMIT 48', (chat.id,))
            draft = _draft('Hermes', ((msg.role, msg.text) for record in rows
                                      if (msg := project_stock_row(*record)) and not msg.display_kind))
            return chat._replace(draft=draft)
    except FileNotFoundError:
        return None
    except (sqlite3.Error, OSError, ValueError, RecursionError) as error:
        raise AgentError('Could not verify the Hermes session store. Use --resume agy:ID for a native chat.') from error


@dataclass
class Link:
    paths: OmhPaths
    cwd: Path
    hermes: str | None = None
    agy: str | None = None
    context: str = ''
    returning: bool = False
    replaces: str | None = None  # the paired agy chat set aside for a new one (`swap`)
    unlinked: str | None = None  # an agy chat whose link could not be saved: only its own ID finds it
    shell: tuple[str, ...] = ()  # the command that opened agy from a shell; empty inside the Hermes terminal

    account: str = MAIN
    sync: bool = False  # fresh confirmation, never read from the saved links
    hooks: bool = False  # separate from Sync, never written to a handoff
    effort: str = ''  # live Hermes setting, never saved with the pair
    next_session: str = ''  # local browser selection, requires a fresh visit
    pending_pair: str = ''  # reopening the same, not-yet-used inline chat, not a browser selection
    detached: bool = False  # don't replace the inline Hermes pairing when browsing
    workflow: str = ''  # user-selected, one-time prefill; never submit on arrival
    # Opening intent lasts only to the next offer. None of this is serialized in the pair or handoff.
    open_new: bool = False
    fast_resume: bool = False
    fork_from: str = ''
    fork_point: str = ''
    extra_dirs: tuple[str, ...] = ()
    recovery: tuple[Composer, list[str]] | None = field(default=None, repr=False)
    drafts: dict[tuple[str, str, str], Composer] = field(default_factory=dict, repr=False)
    hermes_draft: bool = False  # the suspended editor cannot accept a workflow
    timestamps: bool = False
    wallpaper: bool = False
    look: str = ''
    light: bool = False
    motion: bool = False
    vim: bool = False
    pending_count: Callable[[], int] | None = field(default=None, repr=False)
    capabilities: dict[str, tuple[str, ...]] = field(default_factory=dict, repr=False)
    side_draft: str = field(default='', repr=False)
    # These local labels belong to this visit, not even to a copy of the link.
    _events: tuple[tuple[tuple[str, str, str], str], ...] = field(default=(), init=False, repr=False, compare=False)

    @property
    def draft_key(self) -> tuple[str, str, str]:
        return self.scope, self.hermes or '', '' if self.pending_pair else self.agy or ''

    def reopen_current(self, sid: str, *, fast: bool) -> None:
        self.next_session, self.fast_resume = sid, fast
        if self.hermes and not (self.shell or self.detached or self.agy or self.unlinked):
            self.pending_pair = sid

    def keeps_owner(self, target: Link) -> bool:
        """Only an unchanged inline pair or its still-unused replacement may keep the live editor."""
        if not self.hermes or not target.agy or self.detached:
            return False
        pairs = self.pairs()
        current = pairs.get(self.hermes)
        if self.pending_pair:
            # An owner may have no saved messages yet. Check the index even when partner() found none.
            if target.agy != self.pending_pair or target.hermes or target.agy in pairs.values():
                return False
            return current == self.replaces or bool(self.replaces and self.partner(self.replaces) == self.hermes)
        # resolve() can verify a link saved under the Hermes ID from before compression.
        return target.agy == self.agy and (current == self.agy or target.hermes == self.hermes)

    def __post_init__(self) -> None:
        if not valid_name(self.account):
            raise AgentError('Invalid Antigravity account name.')

    @property
    def way_back(self) -> str:
        """The Hermes ID when there is one: it finds the folder and the paired agy chat too."""
        if not self.shell and not self.unlinked and not self.detached:
            choice = '' if self.account == MAIN else ' ' + self.account
            return f'/antigravity{choice} in this Hermes chat'
        account = [] if self.account == MAIN else ['--agy-account', self.account]
        sid = f'agy:{self.unlinked or self.agy}' if self.unlinked or self.detached else self.hermes or self.agy or ''
        return shlex.join([*(self.shell or ('omh', '--antigravity')), *account, '--resume', sid])

    def swap(self) -> None:
        """A new agy chat instead of the paired one, or the paired one again. The pair changes once it is used."""
        self.agy, self.replaces = self.replaces, self.agy

    @property
    def scope(self) -> str:
        identity = [os.path.normcase(os.path.realpath(p)) for p in (self.paths.omh_home, self.paths.hermes_home, self.cwd)]
        if self.account != MAIN:  # keep existing links for agy's normal login byte-for-byte
            identity.append(str(root() / self.account))
        return hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    @property
    def index(self) -> Path:
        return self.paths.omh_home / 'tui' / f'agent-links-{self.scope}.json'

    def pairs(self) -> dict[str, str]:
        return self.read_pairs(self.paths, self.scope)

    @staticmethod
    def read_pairs(paths: OmhPaths, scope: str) -> dict[str, str]:
        # The named-account MCP child may have a different HOME. Use the parent's bound scope.
        if not re.fullmatch('[0-9a-f]{64}', scope):
            raise AgentError('Invalid link scope.')
        path = paths.omh_home / 'tui' / f'agent-links-{scope}.json'
        if path.parent.is_symlink():
            raise AgentError('Refusing a linked agent index directory.')
        if not os.path.lexists(path):
            return {}
        raw = _read_regular(path, _MAX_BYTES)
        try:
            data = json.loads(raw) if raw and len(raw) <= _MAX_BYTES else None
        except (ValueError, RecursionError):
            data = None
        if (not isinstance(data, dict) or len(data) > _MAX_LINKS
                or not all(_hermes_id(k) and valid_session_id(v) for k, v in data.items())
                or len(set(data.values())) != len(data)):
            raise AgentError(f'Invalid agent session links in {path}. Remove that file to start over; no chat is lost.')
        return data

    def linked(self, chat: _Chat) -> str | None:
        """The agy chat a Hermes chat is linked to under any ID it has had, the latest link first."""
        return chat.latest(self.pairs())

    def partner(self, agy: str) -> str | None:
        """The Hermes chat an agy chat is linked to, while Hermes can still open it."""
        sid = next((sid for sid, other in self.pairs().items() if other == agy), None)
        try:
            chat = _saved(self.paths.hermes_home, sid) if sid else None
        except _Hidden:
            return None
        return chat.id if chat and self.linked(chat) == agy else None

    def bind(self, hermes: str, agy: str) -> None:
        """Link two chats one to one. Only the person's choice (`swap`), or a Hermes chat that no longer opens,
        gives up an earlier link."""
        if not _hermes_id(hermes) or not valid_session_id(agy):
            raise AgentError('Missing or invalid native session ID.')
        if self.hermes not in (None, hermes) or self.agy not in (None, agy):
            raise AgentError('The agent session changed during the switch.')
        try:
            directory = self.index.parent
            if directory.is_symlink():
                raise AgentError('Refusing a linked agent index directory.')
            with _locked(directory) as held:
                if not held:
                    raise AgentError('Agent links are busy or unavailable.')
                pairs = self.pairs()
                if pairs.get(hermes) != agy:
                    if pairs.get(hermes) not in (None, self.replaces):
                        raise AgentError('This Hermes chat is already linked to another agy chat.')
                    if self.partner(agy) not in (None, hermes):
                        raise AgentError('This agy chat is already linked to another Hermes chat.')
                    kept = [(chat, other) for chat, other in pairs.items() if chat != hermes and other != agy]
                    # The oldest links give way. Their chats stay and pair up anew the next time.
                    pairs = dict([*kept, (hermes, agy)][-_MAX_LINKS:])
                    _write_private(self.index, json.dumps(pairs).encode())
        except OSError as error:
            raise AgentError('Could not save the agent link.') from error
        self.hermes, self.agy, self.replaces = hermes, agy, None

    def pair(self, hermes: str, agy: str) -> str:
        """`bind`, or why not and how to find the agy chat again: it goes on without its link."""
        try:
            self.bind(hermes, agy)
        except AgentError as error:
            self.agy, self.unlinked = None, agy
            return f'{error} Not linked. Reopen this agy chat with: {self.way_back}'
        return ''

    def stage(self, session_file: Path) -> None:
        """One private launch directory, not a command argument, environment payload or saved transcript."""
        data = {'scope': self.scope, 'account': self.account, 'hermes': self.hermes, 'agy': self.agy,
                'draft': self.context, 'sync': self.sync, 'workflow': self.workflow if workflow(self.workflow) else ''}
        _write_private(session_file.with_name('agent-handoff'), json.dumps(data).encode())


def arrival(session_file: Path, paths: OmhPaths, cwd: Path, stored: str) -> Link | None:
    """Consume only the pending launch's draft, after Hermes confirms the destination. The caller pairs the chats."""
    path = session_file.with_name('agent-handoff')
    try:
        raw = _read_regular(path, _MAX_BYTES)
        if raw is None:
            return None
        path.unlink()
        data = json.loads(raw)
    except (OSError, ValueError, RecursionError) as error:
        raise AgentError('Could not read the one-time handoff.') from error
    if not isinstance(data, dict) or not valid_name(data.get('account', MAIN)):
        return None
    link = Link(paths, cwd, stored, account=data.get('account', MAIN))
    if (data.get('scope') != link.scope or data.get('hermes') not in (None, stored)
            or not (data.get('agy') is None or valid_session_id(data['agy']))
            or not isinstance(data.get('draft'), str) or len(data['draft']) > MAX_CONTEXT):
        return None
    link.agy, link.context = data.get('agy'), data['draft']
    if workflow(data.get('workflow')):
        link.workflow = data['workflow']
    link.sync = data.get('sync') is True and data.get('hermes') == stored and bool(link.agy)
    return link


def for_hermes(paths: OmhPaths, cwd: Path, sid: str, transcript: Transcript, *, account: str = MAIN) -> Link:
    if not _hermes_id(sid):
        raise AgentError('Wait for Hermes to assign a stored session ID before switching.')
    link = Link(paths, cwd, sid, context=from_transcript(transcript, 'Hermes'), account=account)
    pairs = link.pairs()
    link.agy = pairs.get(sid)
    if pairs and not link.agy:
        with suppress(AgentError):  # maybe linked under the ID it had before a compression
            chat = _saved(paths.hermes_home, sid)
            link.agy = link.linked(chat) if chat else None
    return link


def resolve(paths: OmhPaths, cwd: Path, resume: str | None, *, other: Path | None = None, account: str = MAIN) -> Link:
    """A local Hermes ID selects a new or paired native conversation, never an ACP load by that ID.

    It opens in that chat's own folder, where Hermes reopens it too, so the pair is the same from any directory."""
    if resume is None:
        return Link(paths, cwd, account=account)
    if not valid_resume(resume):
        raise AgentError('Invalid session ID.')
    kind, sid = '', resume
    if resume.startswith(('agy:', 'hermes:')):
        kind, _, sid = resume.partition(':')
    homes = [paths.hermes_home]
    if other is not None and other.resolve() != paths.hermes_home.resolve():
        homes.append(other)
    found = []
    for home in homes:
        here = replace(paths, hermes_home=home)
        if kind != 'agy' and (chat := _saved(home, sid)):
            folder = Path(chat.folder) if os.path.isabs(chat.folder) and os.path.isdir(chat.folder) else cwd
            link = Link(here, folder, chat.id, context=chat.draft, account=account)
            link.agy = link.linked(chat)
            found.append(link)
        if kind != 'hermes' and valid_session_id(sid):
            link = Link(here, cwd, agy=sid, account=account)
            try:
                link.hermes = link.partner(sid)
            except AgentError:
                if not kind:
                    raise
            if link.hermes:
                found.append(link)
    if len(found) > 1:
        raise AgentError('Ambiguous session. Choose --hermes-home PATH and --resume hermes:ID or agy:ID.')
    if found:
        return found[0]
    if kind == 'hermes' or not valid_session_id(sid):
        raise AgentError('No Hermes chat with that exact ID here. For another profile, add -p NAME.')
    return Link(paths, cwd, agy=sid, account=account)
