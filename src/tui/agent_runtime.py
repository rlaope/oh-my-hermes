"""Terminal controls shared by the gateway and foreground ACP runtimes.

There is deliberately no generic send, approval, or execution API. The owning
runtime supplies its confirmed settings and handles an explicit apply itself.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import islice
import os
from pathlib import Path
import re
import stat
from typing import Callable, Literal, TYPE_CHECKING

from ..paths import OmhPaths
from .agent_preferences import load_preferences, save_preferences
from .keys import CHAR, Key

if TYPE_CHECKING:
    from .agent_sync import Sync

SWITCH_AGENT = Key(CHAR, 'g', alt=True)
LIVE_PAGES = ('agents', 'dag', 'persistent', 'kanban', 'places', 'inbox', 'signals', 'artifacts', 'bots', 'workspace', 'watches')


def _installed(path: Path) -> list[str]:
    """Names only: browsing must not open a skill, execute it or follow a redirect."""
    names = []
    try:
        if not path.is_absolute() or '..' in path.parts:
            return []
        # A Windows 8.3 name can resolve to another spelling without being a link.
        # Check every component even when the final spelling happens to match.
        for folder in (*reversed(path.parents), path):
            info = folder.lstat()
            if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return []
        with os.scandir(path) as entries:
            for entry in islice(entries, 512):
                if not entry.is_dir(follow_symlinks=False) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', entry.name):
                    continue
                definition = path / entry.name / 'SKILL.md'
                if (not getattr(entry.stat(follow_symlinks=False), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                        and not definition.is_symlink() and definition.is_file()):
                    names.append(entry.name)
    except (OSError, RuntimeError):
        pass
    return sorted(names)


@dataclass(frozen=True)
class AgentRuntime:
    owner: Literal['hermes', 'antigravity']
    paths: OmhPaths
    cwd: Path
    account: str = 'main'

    def preferences(self) -> dict[str, str]:
        return load_preferences(self.paths, self.owner, self.account)

    def defaults(self, arg: str, settings: dict[str, str], apply: Callable[[str, str], None]) -> list[str]:
        """Save only confirmed choices. Changing a provider setting always needs its own command."""
        saved = self.preferences()
        if not arg or arg == 'status':
            values = [f'{k}: {v}' for k, v in sorted(saved.items())]
            return [f'{self.owner} · {self.account} · saved defaults', *(values or ['No saved choices.']),
                    '/defaults save · clear · apply model · apply effort · agent hermes|antigravity',
                    'Display settings load on entry. Model and effort require explicit apply. No permissions saved.']
        if arg in ('apply model', 'apply effort'):
            key = 'model' if arg == 'apply model' else 'thought_level'
            if not saved.get(key):
                return ['No saved value for this setting.']
            apply(key, saved[key])
            return []
        if arg == 'save':
            update = {k: v for k, v in settings.items() if k in ('model', 'thought_level', 'hud', 'theme', 'timestamps', 'wallpaper')}
        elif arg == 'clear':
            update = {k: '' for k in saved if k != 'default_agent'}
        elif arg in ('agent antigravity', 'agent hermes'):
            update = {'default_agent': arg.split()[1]}
        else:
            return ['Use /defaults for settings and the bare omh launch choice.']
        try:
            save_preferences(self.paths, self.owner, update, self.account)
        except (OSError, ValueError):
            return ['Could not save these settings. Check the selected values and private preferences directory.']
        if 'default_agent' in update:
            return [f"Bare omh will open {update['default_agent']}. No login or permissions saved."]
        return [f'{self.owner} preferences ' + ('cleared.' if arg == 'clear' else 'saved. Use /defaults apply model or apply effort to change a session.')]

    def skills(self, query: str) -> list[str]:
        from ..skills.catalog import installable_skill_names

        needle = '' if query == 'refresh' else query.strip().casefold()
        sources = [('Workspace', _installed(self.cwd / '.agents/skills'))]
        if self.account == 'main' and (home := os.environ.get('HOME')) and Path(home).is_absolute():
            sources.append(('Personal', _installed(Path(home) / '.gemini/config/skills')))
        sources.append(('OMH catalog', installable_skill_names()))
        return ['OMH and Antigravity skills · names only · /skills refresh or /skills TEXT',
                'Catalog entries are not proof of installation. Install from a trusted shell.',
                *(f'{origin} · {name}' for origin, names in sources for name in names if needle in name.casefold())]

    def bound(self, sync: Sync) -> bool:
        link = sync.link
        return (link.paths == self.paths and link.cwd == self.cwd and sync.visit.actor == self.owner
                and (self.owner == 'hermes' or link.account == self.account) and link.sync and not link.detached)

    def prepare(self, sync: Sync | None) -> list[str]:
        """Only an existing, still-current grant can prepare a local handoff on arrival."""
        from .agent_objectives import handoff
        from .agent_sync import ERRORS

        try:
            if sync and self.bound(sync):
                board = sync.current()
                rows = handoff(board)
                if sync.current() is board and self.bound(sync):
                    return rows
        except ERRORS:
            pass
        return []

    def report(self, sync: Sync | None, name: str, arg: str) -> list[str]:
        from .agent_sync import ERRORS
        from .agent_workspace import Workspace

        if name == '/skills' and (not sync or not self.bound(sync) or not sync.link.agy):
            return self.skills(arg)
        rows = []
        if name == '/hooks':
            from .antigravity_hooks import hook_progress, inspect_hooks

            rows = inspect_hooks(self.cwd, personal=self.account == 'main')
            if sync and self.bound(sync) and sync.link.hooks:
                try:
                    if state := hook_progress(sync.current()):
                        rows.append(f"Pair: {state['last_event']} · {state['post_invocations']} invocations · "
                                    f"{state['stops']} stops · {state['stop_reason'] or 'reason unknown'}")
                except ERRORS:
                    rows.append('No active hook visit.')
            if arg != 'status' or not sync or not self.bound(sync) or not sync.link.agy:
                return rows
        if name == '/workspace' and arg:
            page, _, query = arg.partition(' ')
            if page in ('skills', 'hooks', 'memory', 'todos', 'conventions', 'goal', 'subgoal'):
                return self.report(sync, '/' + page, query)
            if page in LIVE_PAGES or page == 'live':
                return self.reader(sync, 'workspace' if page == 'live' else page, query)()
        if sync and self.bound(sync) and sync.link.agy:
            try:
                sync.open()
                if (name in ('/skills', '/conventions', '/hooks') or
                        (name == '/memory' and arg.split()[:1] in (['project'], ['review'], ['conventions'], ['compare']))):
                    from .agent_library import report

                    board = sync.current()
                    if name == '/memory' and arg.split()[:1] == ['compare']:
                        refs = arg.split()[1:]
                        if len(set(refs)) != 2 or len(refs) != 2 or not all(
                                re.fullmatch(r'(?:mem|cand)_[0-9a-f]{16}', ref) for ref in refs):
                            return ['Use /memory compare ID ID with two different project records or proposals.']
                        extra = ['Compare · no changes made']
                        for ref in refs:
                            if sync.current() is not board or not self.bound(sync):
                                return ['Sync changed. Reopen the comparison.']
                            extra.extend(report(sync.link, name, 'review ' + ref))
                        extra.append('Propose a correction with /memory capture FACT. Only the operator can replace a record.')
                    else:
                        extra = report(sync.link, name, arg)
                    if sync.current() is board and self.bound(sync):
                        return [*rows, *extra]
                    return ['Sync changed. Reopen the report.']
            except ERRORS:
                return ['No active sync here. Reopen the paired chat with Sync.']
        else:
            sync = None
        return Workspace().report(sync, name, arg)

    def reader(self, sync: Sync | None, page: str, query: str = '') -> Callable[[], list[str]]:
        """A refresh can outlive the screen; it cannot renew its own grant or return stale data."""
        from .agent_observe import observe
        from .agent_sync import ERRORS

        def read() -> list[str]:
            if not sync or not self.bound(sync) or page not in LIVE_PAGES:
                return ['Sync off. Choose Sync at entry and establish a pair first.']
            try:
                before = sync.current()
                rows = observe(sync.link, page, query)
                if sync.current() is before and self.bound(sync):
                    return rows
            except ERRORS:
                pass
            return ['No active sync for this view. Nothing refreshed.']

        return read
