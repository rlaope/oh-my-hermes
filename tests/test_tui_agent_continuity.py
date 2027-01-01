"""Local pair and context pickers over disposable, explicitly shared sessions."""
from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from importlib.util import find_spec
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from omh.mcp import agent_work
from omh.paths import OmhPaths
from omh.tui import agent_switch as switch
from omh.tui.agent_sync import Sync
from omh.tui.antigravity_session import Session
from omh.tui.transcript import AssistantBlock


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.cwd = self.root / 'project'
        self.cwd.mkdir()
        self.paths = OmhPaths(self.root / 'omh', self.root / 'profile')
        self.paths.hermes_home.mkdir()
        self.state = self.paths.hermes_home / 'state.db'
        self.enterContext(patch.object(switch, 'root', return_value=self.root / 'accounts'))
        with closing(sqlite3.connect(self.state)) as db, db:
            # An idle WAL store. Inventory needs message IDs, never message bodies.
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE sessions(id TEXT PRIMARY KEY, source, cwd, hidden, archived,
                    parent_session_id, model_config, ended_at, end_reason, title);
                CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT);
            ''')
        self.chat_row('home')
        self.link = switch.Link(self.paths, self.cwd, sync=True)
        self.link.bind('home', 'native')
        self.sync = Sync(self.link, 'hermes')
        self.addCleanup(self.sync.close)
        self.sync.open()
        self.board = self.sync.current()
        self.sent = []
        self.chat = Session(self.sent.append, self.paths, 'native', True)
        self.chat.session_id = 'native'
        self.chat.transcript.cwd = str(self.cwd)

    def api(self):
        self.assertIsNotNone(find_spec('omh.tui.agent_continuity'), 'missing local continuity projections')
        from omh.tui import agent_continuity
        return agent_continuity

    def chat_row(self, sid, *, source='cli', cwd=None, hidden=0, archived=0, parent=None, config=None,
                 closed=False, empty=False):
        with closing(sqlite3.connect(self.state)) as db, db:
            db.execute('INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?)',
                       (sid, source, str(self.cwd if cwd is None else cwd), hidden, archived, parent, config,
                        1 if closed else None, 'compression' if closed else None, 'private-title\x1b[2J'))
            if not empty:
                db.execute('INSERT INTO messages(session_id) VALUES (?)', (sid,))

    def snapshot(self):
        return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in self.root.rglob('*') if p.is_file()}

    def test_only_current_visible_workspace_bindings_without_reading_messages_or_grants(self):
        for sid, fields in [('visible', {}), ('foreign', dict(cwd=self.root)), ('unknown', dict(cwd='')),
                            ('hidden', dict(hidden=1)), ('archived', dict(archived=1)), ('empty', dict(empty=True)),
                            ('worker', dict(source='subagent')), ('delegate', dict(config='{"_delegate_from":"h"}'))]:
            self.chat_row(sid, **fields)
            switch.Link(self.paths, self.cwd).bind(sid, 'agy-' + sid)
        switch.Link(self.paths, self.cwd).bind('deleted', 'gone')
        for field in (dict(account='blue'), dict(cwd=self.root),
                      dict(paths=OmhPaths(self.paths.omh_home, self.root / 'other-profile'))):
            replace(self.link, hermes=None, agy=None, **field).bind('visible', 'other')
        api = self.api()
        before = self.snapshot()
        with patch.object(agent_work, 'connect', side_effect=AssertionError('must not discover a grant')):
            rows = api.pairs(self.link)
        self.assertCountEqual([(h, a) for _, h, a in rows], [('home', 'native'), ('visible', 'agy-visible')])
        for label, hermes, agy in rows:
            self.assertTrue(label.isprintable() and len(label) <= 320)
            self.assertIn(hermes, label)
            self.assertIn(agy, label)
            self.assertNotIn('private-title', label)
        self.assertEqual(before, self.snapshot())
        self.assertEqual((self.link.hermes, self.link.agy), ('home', 'native'))

    def test_compression_follows_the_latest_visible_chat_and_only_the_winning_binding(self):
        self.chat_row('old', closed=True)
        self.chat_row('new', parent='old')
        switch.Link(self.paths, self.cwd).bind('old', 'first')
        api = self.api()
        self.assertIn(('new', 'first'), [row[1:] for row in api.pairs(self.link)])
        switch.Link(self.paths, self.cwd).bind('new', 'second')
        self.assertCountEqual([row[1:] for row in api.pairs(self.link)], [('new', 'second'), ('home', 'native')])
        with closing(sqlite3.connect(self.state)) as db, db:
            db.execute("UPDATE sessions SET hidden = 1 WHERE id = 'new'")
        self.assertEqual([row[1:] for row in api.pairs(self.link)], [('home', 'native')])

    def test_timeline_counts_completed_and_outstanding_work_without_consuming_it(self):
        from omh.tui.agent_workspace import _edit

        _edit(self.board, 'add 0 Build')
        _edit(self.board, 'claim 1 1')
        _edit(self.board, 'done 2 1')
        _edit(self.board, 'add 3 Package')
        before = self.snapshot()
        rows = self.api().timeline(self.link)
        self.assertIn('1 done · 1 outstanding', ' '.join(rows))
        self.assertEqual(before, self.snapshot())

    def test_timeline_orders_latest_revisions_and_keeps_only_visit_local_labels(self):
        self.board.checkpoint({'goal': 'Sort mail', 'internal': 'hidden-data'})
        self.board.call('omh_plan_upsert', dict(revision=1, goal='Plan the release', steps=['Draft']))
        self.board.call('omh_handoff_write', dict(revision=2, summary='Draft ready', decisions='Ship later'))
        replace(self.board, actor='antigravity').checkpoint({'branch': 'next'}, delivered=3)
        self.board.call('omh_handoff_write', dict(revision=4, summary='Revised draft', decisions='Ship Friday'))
        api = self.api()
        before = self.snapshot()
        api.record(self.link, 'switch')
        api.record(self.link, 'fork')
        api.record(self.link, 'switch\x1b[2J private-detail')
        api.record(self.link, 'unrelated private-detail')
        rows = api.timeline(self.link)
        self.assertTrue(all(row.isprintable() and 0 < len(row) <= 320 for row in rows))
        text = '\n'.join(rows)
        for term in ('Sort mail', 'Plan the release', 'Antigravity', 'Revised draft', 'Ship Friday'):
            self.assertIn(term, text)
        self.assertLess(text.index('Sort mail'), text.index('Plan the release'))
        self.assertLess(text.index('Plan the release'), text.index('Revised draft'))
        for term in ('Ship later', 'hidden-data', 'private-detail'):
            self.assertNotIn(term, text)
        self.assertIn('switch', text.lower())
        self.assertIn('fork', text.lower())
        self.assertNotIn('fork', '\n'.join(api.timeline(replace(self.link))).lower())
        for _ in range(100):
            api.record(self.link, 'fork')
        limited = '\n'.join(api.timeline(self.link)).lower()
        self.assertNotIn('switch', limited)
        self.assertLessEqual(limited.count('fork'), 32)
        self.assertEqual(self.snapshot(), before)
        self.assertIs(self.sync.current(), self.board)

    def test_drafts_quote_only_visible_text_plans_saved_file_names_and_decisions(self):
        (self.cwd / 'notes.md').write_text('private-body', encoding='utf-8')
        self.board.checkpoint({'changed_files': ['notes.md', '../outside', '/absolute', '.ssh/id_rsa',
                                                 'secret.txt', 'bad\npath', 'C:\\foreign'],
                               'raw': 'hidden-checkpoint'})
        self.board.call('omh_plan_upsert', dict(revision=1, goal='Goal', steps=['Shared step']))
        self.board.call('omh_handoff_write', dict(revision=2, summary='Not a decision', decisions='!Keep both'))
        transcript = self.chat.transcript
        transcript.add_user('/reset\n!run\x1b[2J\u202e')
        transcript.add_assistant('Visible reply')
        transcript.add_user(switch._draft('Hermes', [('user', 'stale-quote')]) + 'Only my new request')
        transcript.add_user('authorization: withheld-detail')
        transcript.add_notice('private-notice')
        transcript.add_answer('private-approval', 'info')
        transcript.add_output('private-output')
        transcript.blocks.append(AssistantBlock('unfinished'))
        self.chat.plan = ['[pending] Agent step', 'token=hidden-plan']
        self.link.context = 'unselected-context'
        api = self.api()
        before = self.snapshot()
        rows = api.choices(self.link, self.chat)
        drafts = '\n'.join(text for _, text in rows)
        for visible in ('/reset', '!run', 'Visible reply', 'Only my new request', 'notes.md',
                        'Agent step', 'Shared step', '!Keep both'):
            self.assertIn(visible, drafts)
        for private in ('private-', 'stale-quote', 'withheld-detail', 'unfinished', 'hidden-', 'Not a decision',
                        'unselected-context', 'outside', 'absolute', 'id_rsa', 'secret.txt', 'bad', 'foreign',
                        '\x1b', '\u202e'):
            self.assertNotIn(private, str(rows) if private.isprintable() else drafts)
        for label, text in rows:
            self.assertTrue(label.isprintable() and 0 < len(label) <= 160)
            self.assertTrue(0 < len(text) <= switch.MAX_CONTEXT)
            self.assertFalse(any(line.lstrip().startswith(('/', '!')) for line in text.splitlines()))
            self.assertTrue(text.startswith(switch._START) and text.endswith(switch._END))
        self.assertFalse(self.sent)
        self.assertEqual(self.link.context, 'unselected-context')
        self.assertEqual(self.snapshot(), before)

    def test_bounded_choices_require_the_current_chat_account_and_folder(self):
        for i in range(150):
            self.chat.transcript.add_user(f'Message {i} ' + 'x' * 16000)
        self.chat.plan = ['Step ' + str(i) for i in range(150)]
        api = self.api()
        rows = api.choices(self.link, self.chat)
        self.assertTrue(0 < len(rows) <= 96)
        self.assertTrue(all(len(text) <= switch.MAX_CONTEXT for _, text in rows))
        self.assertIn('Message 149 ', str(rows))
        self.assertNotIn('Message 0 ', str(rows))
        for owner, name, value in ((self.chat, 'session_id', 'other'), (self.chat, 'named_account', 'blue'),
                                   (self.chat.transcript, 'cwd', str(self.root))):
            with self.subTest(name=name), patch.object(owner, name, value):
                self.assertEqual(api.choices(self.link, self.chat), [])

    def test_detached_paused_or_replaced_links_cannot_recover_a_checkpoint(self):
        self.board.call('omh_handoff_write', dict(revision=0, summary='Never recover', decisions='Never recover'))
        self.chat.transcript.add_user('Never recover')
        api = self.api()

        def unavailable(link):
            before = self.snapshot()
            self.assertEqual(api.pairs(link), [])
            self.assertEqual(api.choices(link, self.chat), [])
            self.assertNotIn('Never recover', str(api.timeline(link)))
            self.assertEqual(self.snapshot(), before)

        for changes in (dict(sync=False), dict(detached=True), dict(hermes='missing'), dict(agy='other'),
                        dict(account='other'), dict(cwd=self.root), dict(unlinked='native')):
            with self.subTest(changes=changes):
                unavailable(replace(self.link, **changes))
        self.sync.pause()
        unavailable(self.link)
        self.sync.resume()
        alternate = replace(self.link)
        alternate.swap()
        alternate.bind('home', 'replacement')
        unavailable(self.link)

    def test_link_ui_fields_are_appended_and_never_persist(self):
        link = switch.Link(self.paths, self.cwd, 'home', 'native', 'draft', True)
        self.assertTrue(hasattr(link, 'vim'), 'Link needs transient UI state')
        self.assertEqual((link.vim, link.pending_count, link.capabilities, link.side_draft), (False, None, {}, ''))
        link.vim = True
        link.pending_count = lambda: 7
        link.capabilities['antigravity'] = ('private-feature',)
        link.side_draft = 'private-draft'
        self.assertNotIn('private-', repr(link))
        self.assertEqual(self.link.capabilities, {})
        marker = self.root / 'marker'
        link.stage(marker)
        saved = json.loads((self.root / 'agent-handoff').read_bytes())
        self.assertEqual(set(saved), {'scope', 'account', 'hermes', 'agy', 'draft', 'sync', 'workflow'})
        self.assertNotIn('private-', str(saved))
        self.assertEqual(json.loads(link.index.read_bytes()), {'home': 'native'})
        arrived = switch.arrival(marker, self.paths, self.cwd, 'home')
        self.assertEqual(arrived.context, 'draft')
        self.assertEqual((arrived.vim, arrived.pending_count, arrived.capabilities, arrived.side_draft),
                         (False, None, {}, ''))
