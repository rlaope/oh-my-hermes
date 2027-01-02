"""Visit-local selection from a paired dashboard. Never dispatch a Hermes action."""
from __future__ import annotations

from typing import TYPE_CHECKING

from . import agent_continuity, agent_observe
from .agent_sync import ERRORS
from .antigravity_work import workflow
from .composer import ComposerAction, SUBMIT
from .markdown import clean_text
from .transcript import NOTICE_WARN

if TYPE_CHECKING:
    from .antigravity_view import View


class Panels:
    def __init__(self, view: View) -> None:
        self.view = view
        self.board = None
        self.kind = ''
        self.to_hermes = False

    def _current(self, *, first: bool = False) -> bool:
        view = self.view
        try:
            sync = view.sync
            if (not sync or sync.link is not view.link or view.link.agy != view.chat.session_id
                    or not view.runtime.bound(sync)):
                return False
            if first:
                self.board = sync.current()
            return self.board is not None and self.board is sync.current()
        except ERRORS:
            return False

    def _changed(self) -> None:
        self.view.chat.feedback('No current Sync selection. Reopen the paired report and choose again.', NOTICE_WARN)

    def _menu(self, key: str, title: str, rows: list[tuple[str, str]]) -> None:
        from .antigravity_view import Menu

        if not self._current():
            self._changed()
        elif not rows:
            self.view.chat.feedback('No available items in this pair.')
        else:
            self.view.menu = Menu(title, key, [(clean_text(label), value) for label, value in rows])

    def open(self, name: str, arg: str, action: ComposerAction) -> None:
        view, link = self.view, self.view.link
        if (view.has_draft or view.queue or view.chat.pending or action.chips or action.images
                or (arg and name not in ('/transfer', '/request', '/conventions'))):
            view.chat.feedback('Use a visible command with an empty editor and queue.')
            return
        if view.sync:
            view.runtime.report(view.sync, '/sync', 'status')
        if not self._current(first=True):
            self._changed()
            return
        if name == '/timeline':
            rows = agent_continuity.timeline(link)
            if self._current():
                view.browser.report('Pair timeline', rows)
            else:
                self._changed()
        elif name == '/pairs':
            self._menu('pairs', 'Pairs · fresh consent on switch',
                       [(label, agy) for label, _, agy in agent_continuity.pairs(link)])
        elif name == '/request':
            self._request(action, arg)
        elif name == '/conventions':
            from .agent_library import convention_draft

            quote = convention_draft(link, arg.removeprefix('draft').strip())
            if not self._current():
                self._changed()
            elif quote:
                view.composer.replace(0, 0, quote)
                view.staged = True
                view.chat.feedback('Project reference only. Edit before sending; no agent settings changed.')
            else:
                view.chat.feedback('Use /conventions draft mem_ID with an approved project convention.')
        elif arg in ('', 'hermes'):
            self.to_hermes = arg == 'hermes'
            self._menu('transfer', 'Choose a quote · ' + ('return to Hermes' if self.to_hermes else 'edit here'),
                       agent_continuity.choices(link, view.chat))
        else:
            view.chat.feedback('Use /transfer to edit here or /transfer hermes to take one quote back.')

    def _request(self, action: ComposerAction, command: str) -> None:
        if not workflow(command):
            self.view.chat.feedback('Use /request with /dag GOAL, /agents TASK, /kanban or /persistent pause|resume|stop.')
            return
        if not self._current():
            self._changed()
            return
        self.view._transfer(action, command, board=self.board)

    def drill(self, kind: str) -> None:
        """Right opens a new selection snapshot, not the row at a stale screen offset."""
        view = self.view
        if kind in ('tasks', 'persistent') and (view.has_draft or view.chat.pending or view.queue):
            view.chat.feedback('Finish the current turn, draft and queue before staging an action.')
            return
        view.browser.close()
        if not self._current(first=True):
            self._changed()
            return
        self.kind = kind
        if kind == 'persistent':
            self._menu('requests', 'Stage for Hermes review', [(f'/persistent {op}', f'/persistent {op}')
                                                               for op in ('status', 'pause', 'resume', 'stop')])
        elif kind == 'tasks':
            self._menu('tasks', 'Shared tasks · select to edit', view.work.tasks)
        else:
            items = agent_observe.details(view.link, kind)
            self._menu('inspect', kind.title() + ' · saved items', [(label, label) for label, _ in items])

    def choose(self, key: str, label: str, value: str) -> None:
        view, link = self.view, self.view.link
        if not self._current():
            self._changed()
            return
        if key == 'inspect':
            rows = dict(agent_observe.details(link, self.kind)).get(value)
            if rows is not None and self._current():
                view.browser.report(label, rows)
                return
        elif view.has_draft or view.chat.pending or view.queue:
            view.chat.feedback('The editor is no longer available. Nothing staged.')
            return
        elif key == 'pairs':
            valid = any((label, value) == (title, agy) for title, _, agy in agent_continuity.pairs(link))
            if valid and self._current():
                if value != view.chat.session_id:
                    link.next_session, link.fast_resume, link.extra_dirs = value, view.chat.supports_resume, ()
                    view.done = True
                return
        elif key == 'transfer':
            if (label, value) in agent_continuity.choices(link, view.chat) and self._current():
                if self.to_hermes:
                    link.context = value
                    link.returning = view.done = True
                else:
                    view.composer.replace(0, 0, value)
                    view.staged = True
                    view.chat.feedback('Quote only. Review before sending.')
                return
        elif key == 'requests':
            self._request(ComposerAction(SUBMIT, value), value)
            return
        elif key in ('tasks', 'actions'):
            try:
                version = self.board.call('omh_task_list', {})['revision']
            except ERRORS:
                version = None
            if version is not None and version == view.work.revision and self._current():
                if key == 'tasks':
                    self._menu('actions', 'Draft an edit · Enter again in editor to submit',
                               [(f'{op} · {label}', f'/kanban {op} {value}') for op in ('claim', 'block', 'release', 'done')])
                else:
                    view.composer.replace(0, 0, value)
                    view.staged = True
                return
        self._changed()
