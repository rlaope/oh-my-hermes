"""Read the paired dashboards against disposable native stores, without a running agent."""
from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from importlib.util import find_spec
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

def setUpModule():
    # Keep imports and every reader off the machine's actual homes, even in discovery.
    home = unittest.enterModuleContext(tempfile.TemporaryDirectory())
    unittest.enterModuleContext(patch.dict(os.environ, HOME=home, TMPDIR=home, clear=True))
    global Board, pair_key, OmhPaths, dag_run, delegation_ledger, Persistent, state_path, Link
    from omh.mcp.agent_work import Board, pair_key
    from omh.paths import OmhPaths
    from omh.plugin_bundle.omh import dag_run, delegation_ledger
    from omh.plugin_bundle.omh.persistent import Persistent
    from omh.plugin_bundle.omh.persistent_input import state_path
    from omh.tui.agent_switch import Link


PAGES = ('agents', 'dag', 'kanban', 'persistent', 'places', 'inbox', 'signals', 'artifacts', 'bots', 'workspace')


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding='utf-8')


class ObserveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.cwd = self.root / 'repo'
        self.cwd.mkdir()
        self.home = self.root / 'hermes' / 'profiles' / 'blue'
        self.home.mkdir(parents=True)
        self.omh = self.root / 'omh'
        self.paths = OmhPaths(self.omh, self.home)
        self.link = Link(self.paths, self.cwd, sync=True)
        self.link.bind('chat', 'guest')
        self.state = self.home / 'state.db'
        self.now = time.time()

    def observe(self, page, query='', *, link=None):
        self.assertIsNotNone(find_spec('omh.tui.agent_observe'), 'missing paired dashboard projection')
        from omh.tui.agent_observe import observe

        rows = observe(link or self.link, page, query)
        self.assertIsInstance(rows, list)
        self.assertTrue(0 < len(rows) <= 200)
        self.assertTrue(all(row.isprintable() and 0 < len(row) <= 320 for row in rows))
        return '\n'.join(rows)

    def sessions(self):
        with closing(sqlite3.connect(self.state)) as db, db:
            db.executescript('''
                CREATE TABLE sessions(id TEXT PRIMARY KEY, source, model, model_config, cwd, project_id,
                    started_at, ended_at, end_reason, parent_session_id, last_read_at, hidden DEFAULT 0);
                CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id, role, content, tool_name, active DEFAULT 1);
                CREATE TABLE session_model_usage(session_id, model, last_seen);
            ''')
            db.execute("INSERT INTO sessions (id,source,cwd,project_id) VALUES ('chat','tui',?,'project-x')",
                       (str(self.cwd),))
            db.execute("INSERT INTO sessions (id,source,cwd,project_id) VALUES ('other','tui',?,'elsewhere')",
                       (str(self.root / 'other'),))

    def ledger(self, children, owner='chat'):
        path = delegation_ledger.ledger_path(self.omh, owner)
        save(path, dict(schema_version='delegation_ledger/v1', session_id=owner,
                        children=children, updated_at=self.now))
        return path

    def dag(self, run='release', *, owner='chat', root=None, checked=False):
        build = dict(id='build', label='Compile', category='quick', role='build', depends_on=[],
                     prompt='private prompt', write_scope=['code.py'], attempts=[dict(n=1, outcome='accepted')])
        verify = dict(id='verify', label='Smoke test', category='quick', role='verify', depends_on=['build'],
                      prompt='private prompt', write_scope=[], attempts=[])
        if checked:
            verify['attempts'].append(dict(n=1, token='not-for-display', outcome='accepted', handoff_checked=True,
                                           criteria={'unit': 'met', 'paper': 'met', 'missing': 'met'},
                                           observed_criteria={'unit': {'status': 'passed', 'tree_digest': 'd',
                                                                        'check': 'suite'}}))
        data = dict(schema_version='omh_dag/v1', session_id=owner, run=run, name='Publish', updated_at=self.now,
                    workspace_root=str(root or self.cwd), nodes=[build, verify], repairs={},
                    criteria=[dict(id='unit', text='Run suite', check='suite'), dict(id='paper', text='Note'),
                              dict(id='missing', text='No receipt', check='lint')])
        path = dag_run.record_path(self.omh, owner, run)
        save(path, data)
        self.assertIsNotNone(dag_run.read_run(path))
        return path

    def test_refuses_detached_changed_or_unconfirmed_pair_and_unknown_page(self):
        self.dag()
        for link in (replace(self.link, sync=False), replace(self.link, detached=True),
                     replace(self.link, agy='other'), replace(self.link, hermes=None),
                     replace(self.link, cwd=self.root), replace(self.link, account='another')):
            text = self.observe('dag', link=link)
            self.assertIn('unavailable', text.lower())
            self.assertNotIn('Compile', text)
        self.assertIn('unavailable', self.observe('../../anything').lower())

    def test_agents_native_activity_closed_results_failures_stale_and_reload(self):
        self.sessions()
        with closing(sqlite3.connect(self.state)) as db, db:
            for who, parent in [('live-child', 'chat'), ('stranger', 'other')]:
                db.execute('INSERT INTO sessions (id,source,model,model_config,started_at) VALUES (?,?,?,?,?)',
                           (who, 'subagent', 'model-' + who, json.dumps({'_delegate_from': parent}), self.now))
                db.execute('INSERT INTO session_model_usage VALUES (?,?,?)', (who, 'test', self.now))
        children = [dict(subagent_id=who, child_session_id=who, parent_session_id='chat', started_at=self.now - 10,
                         stop={'status': result, 'observed_at': self.now}, exit={'exit_reason': reason})
                    for who, result, reason in [('worker-a', 'completed', 'final_answer'),
                                                ('worker-b', 'failed', 'budget_exhausted')]]
        children[0]['exit'].update(truncated=False, schema_valid=True)
        children[1]['exit'].update(truncated=True, schema_valid=False)
        children += [dict(subagent_id='old', child_session_id='old-child', parent_session_id='chat',
                          started_at=self.now - 7200),
                     dict(subagent_id='unrelated', child_session_id='bad', parent_session_id='other',
                          started_at=self.now)]
        self.ledger(children)
        self.ledger([dict(subagent_id='outsider', child_session_id='bad', started_at=self.now)], 'other')
        text = self.observe('agents')
        for item in ('model-live-child', 'running', 'worker-a', 'final_answer', 'worker-b', 'failed',
                     'budget_exhausted', 'stale'):
            self.assertIn(item, text)
        for item in ('stranger', 'unrelated', 'outsider'):
            self.assertNotIn(item, text)
        failed = self.observe('agents', 'Worker-B')
        self.assertNotIn('worker-a', failed)
        completed = self.observe('agents', 'worker-a')
        self.assertIn('final_answer', completed)
        for warning in ('truncated', 'invalid result'):
            self.assertIn(warning, failed)
            self.assertNotIn(warning, completed)
        self.ledger([])
        self.assertNotIn('worker-b', self.observe('agents'))

    def test_dag_query_reopens_exact_run_and_distinguishes_receipts(self):
        self.dag('current')
        self.dag('foreign', owner='other')
        self.dag('other-project', root=self.root / 'different')
        selected = self.dag(checked=True)
        runs = self.observe('dag', 'runs')
        self.assertIn('current', runs)
        self.assertIn('release', runs)
        self.assertNotIn('foreign', runs)
        self.assertNotIn('other-project', runs)
        text = self.observe('dag', 'release')
        self.assertIn('Compile', text)
        self.assertRegex(text, r'verify[^\n]*depends on build')
        self.assertRegex(text, r'unit[^\n]*observed')
        self.assertRegex(text, r'paper[^\n]*reported')
        self.assertRegex(text, r'missing[^\n]*unobserved')
        self.assertNotIn('private prompt', text)
        self.assertNotIn('not-for-display', text)
        selected.unlink()
        self.assertNotIn('Compile', self.observe('dag', 'release'))
        self.assertIn('ready', self.observe('dag', 'current'))

    def test_dag_headline_requires_every_pass_observed_in_runs_and_detail(self):
        path = self.dag(checked=True)
        record = json.loads(path.read_text(encoding='utf-8'))
        unit, paper, _ = record['criteria']
        attempt = record['nodes'][1]['attempts'][0]
        receipt = attempt['observed_criteria']
        for criteria, expected in (([paper], 'reported'), ([unit, paper], 'reported'), ([unit], 'verified')):
            record['criteria'] = criteria
            attempt['criteria'] = {item['id']: 'met' for item in criteria}
            attempt['observed_criteria'] = receipt if unit in criteria else {}
            save(path, record)
            saved = dag_run.read_run(path)
            self.assertEqual(dag_run.goal_verdict(saved, dag_run.derive(saved, [], self.now))[0], 'verified')
            for query in ('runs', 'release'):
                with self.subTest(criteria=list(attempt['criteria']), query=query):
                    self.assertRegex(self.observe('dag', query), rf'release · [^\n]* · done · {expected} · ')

    def board(self):
        location = self.home.parents[1] / 'kanban'
        directory = location / 'boards' / 'team'
        directory.mkdir(parents=True)
        (location / 'current').write_text('team')
        path = directory / 'kanban.db'
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('''CREATE TABLE tasks(id, title, status, assignee, block_kind, claim_lock, worker_pid,
                           current_run_id, model_override, provider_override, project_id, session_id, body)''')
            db.executemany('''INSERT INTO tasks(id,title,status,assignee,project_id,session_id,body)
                              VALUES (?,?,'blocked','blue',?,?,?)''', [
                ('t-1234', 'Check packaging', 'project-x', 'chat', 'Waiting for release'),
                ('t-1235', 'Other project', 'elsewhere', 'other', 'not for us'),
            ])
        return path

    def test_kanban_reads_real_current_board_filters_project_and_honours_fencing(self):
        self.sessions()
        self.projects()
        path = self.board()
        with patch.dict(os.environ, HERMES_KANBAN_HOME=str(self.root / 'not-selected'), HERMES_KANBAN_BOARD='else'):
            text = self.observe('kanban', 't-1234')
        for item in ('team/t-1234', 'blocked', 'Check packaging', 'blue', 'project-x', 'Waiting for release'):
            self.assertIn(item, text)
        self.assertNotIn('Other project', self.observe('kanban'))
        with patch.dict(os.environ, HERMES_KANBAN_TASK='worker'):
            self.assertIn('unavailable', self.observe('kanban').lower())
        path.unlink()
        self.assertIn('unavailable', self.observe('kanban').lower())
        self.assertFalse(path.exists())

    def projects(self):
        path = self.home.parents[1] / 'projects.db'
        with closing(sqlite3.connect(path)) as db, db:
            self.assertEqual(db.execute('PRAGMA journal_mode=WAL').fetchone()[0], 'wal')
            db.executescript('''
                CREATE TABLE projects(id, name, primary_path, archived);
                CREATE TABLE project_folders(project_id, path, is_primary, added_at);
                CREATE TABLE project_agents(project_id, profile);
                INSERT INTO project_agents VALUES ('red-only','red'), ('elsewhere','blue'), ('project-x','blue');
            ''')
            db.executemany('INSERT INTO projects VALUES (?,?,?,0)', [
                ('red-only', 'Red', str(self.cwd)), ('elsewhere', 'Outer', str(self.root)),
                ('project-x', 'Inner', None),
            ])
            db.execute("INSERT INTO project_folders VALUES ('project-x',?,0,1)", (str(self.cwd),))

    def test_kanban_infers_visible_workspace_project_and_intersects_session_on_search(self):
        self.sessions()
        self.projects()
        with closing(sqlite3.connect(self.state)) as db, db:
            db.execute("UPDATE sessions SET project_id=NULL WHERE id='chat'")
        with closing(sqlite3.connect(self.board())) as db, db:
            db.execute("UPDATE tasks SET session_id=NULL WHERE id='t-1235'")
            db.executemany("INSERT INTO tasks(id,title,status,project_id,session_id,body) VALUES (?,?,'blocked',?,?,?)", [
                ('t-1236', 'Shared here', 'project-x', '', 'Local note'),
                ('t-1237', 'Wrong chat', 'project-x', 'other', 'Other note'),
                ('t-1238', 'Wrong project', 'elsewhere', 'chat', 'Wrong note'),
                ('t-1239', 'Wrong profile', 'red-only', '', 'Red note'),
            ])
        before = {p: p.stat().st_mtime_ns for p in self.root.rglob('*')}
        with patch('subprocess.Popen', side_effect=AssertionError('must not run Git')):
            text = self.observe('kanban')
            search = self.observe('kanban', 'team/t-1235')
            local = self.observe('kanban', 't-1236')
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.root.rglob('*')})
        self.assertIn('Check packaging', text)
        self.assertIn('Local note', local)
        self.assertNotIn('not for us', search)
        self.assertIn('project project-x', text)
        for title in ('Other project', 'Wrong chat', 'Wrong project', 'Wrong profile'):
            self.assertNotIn(title, text)

    def test_kanban_revalidates_stored_project_before_showing_unbound_tickets(self):
        self.sessions()
        with closing(sqlite3.connect(self.state)) as db, db:
            db.execute("UPDATE sessions SET project_id='red-only' WHERE id='chat'")
        with closing(sqlite3.connect(self.board())) as db, db:
            db.execute("INSERT INTO tasks(id,title,status,project_id,session_id,body) "
                       "VALUES ('t-1239','Other profile','blocked','red-only','','Red note')")
        with self.subTest(catalog='missing'):
            self.assertNotIn('Red note', self.observe('kanban', 't-1239'))
        self.projects()
        with self.subTest(catalog='reassigned'):
            self.assertNotIn('Red note', self.observe('kanban', 't-1239'))
            self.assertIn('Waiting for release', self.observe('kanban', 't-1234'))
        with closing(sqlite3.connect(self.home.parents[1] / 'projects.db')) as db, db:
            db.execute("INSERT INTO project_agents VALUES ('red-only', 'blue')")
        self.assertIn('Red note', self.observe('kanban', 't-1239'))
        with closing(sqlite3.connect(self.home.parents[1] / 'projects.db')) as db, db:
            db.execute("UPDATE projects SET archived=1 WHERE id='red-only'")
        self.assertNotIn('Other profile', self.observe('kanban'))
        self.assertIn('project project-x', self.observe('kanban'))

    def test_kanban_no_project_requires_a_bound_session_before_page_limit(self):
        self.sessions()
        self.projects()
        with closing(sqlite3.connect(self.state)) as db, db:
            # Empty is an explicit removal, even inside a matching project folder.
            db.execute("UPDATE sessions SET project_id='' WHERE id='chat'")
        path = self.board()
        with closing(sqlite3.connect(path)) as db, db:
            db.executemany("INSERT INTO tasks(id,title,status,project_id) VALUES (?,'Unbound','blocked','project-x')",
                           [(f't-{i:04d}',) for i in range(121)])
        text = self.observe('kanban')
        self.assertIn('Check packaging', text)
        self.assertNotIn('Unbound', text)
        self.assertNotIn('Partial board', text)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('ALTER TABLE tasks RENAME COLUMN session_id TO old_session_id')
        self.assertNotIn('Waiting for release', self.observe('kanban', 't-1234'))

    def test_kanban_missing_project_store_or_binding_columns_never_opens_the_board(self):
        self.sessions()
        with closing(sqlite3.connect(self.state)) as db, db:
            db.execute("UPDATE sessions SET project_id=NULL WHERE id='chat'")
        path = self.board()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE tasks SET session_id='' WHERE id='t-1235'")
        for column in ('project_id', 'session_id'):
            with self.subTest(column=column):
                self.assertIn('Check packaging', self.observe('kanban'))
                self.assertNotIn('not for us', self.observe('kanban', 't-1235'))
            with closing(sqlite3.connect(path)) as db, db:
                db.execute(f'ALTER TABLE tasks RENAME COLUMN {column} TO old_{column}')
        self.assertIn('unavailable', self.observe('kanban', 't-1234').lower())

    def test_saved_persistent_state_is_not_the_reopened_controller_or_a_live_claim(self):
        mode = Persistent(self.omh, self.home, 'chat')
        mode.command('start', 'private objective')
        self.assertEqual(mode.recorded_goal()[0], 'active')
        path = state_path(self.omh, self.home, 'chat')
        before = path.read_bytes()
        text = self.observe('persistent')
        self.assertIn('active', text)
        self.assertIn('saved', text.lower())
        self.assertIn('1/50', text)
        self.assertNotIn('paused', text)
        self.assertNotIn('private objective', text)
        self.assertEqual(before, path.read_bytes())
        path.write_text('broken')
        self.assertIn('unavailable', self.observe('persistent').lower())

    def places(self):
        self.sessions()
        with closing(sqlite3.connect(self.state)) as db, db:
            db.execute('''INSERT INTO sessions (id,source,model_config,started_at,last_read_at,ended_at)
                          VALUES ('cron-1','cron',?,1,0,2)''', (json.dumps({'cron_inbox': {
                              'job_name': 'Nightly', 'job_id': 'job-1', 'preview': 'private preview'}}),))
            db.executemany('INSERT INTO messages(session_id,role,content,tool_name,active) VALUES (?,?,?,?,?)', [
                ('chat', 'assistant', 'MEDIA: /never/open/example.pdf', '', 1),
                ('chat', 'tool', 'private tool body', 'write_file', 1),
                ('chat', 'assistant', 'MEDIA: /inactive.pdf', '', 0),
                ('other', 'assistant', 'MEDIA: /not-ours.pdf', '', 1),
            ])
        save(self.home / 'cron' / 'suggestions.json', [dict(id='s1', title='Review schedule')])
        save(self.home / 'gateway_state.json', dict(gateway_state='starting', platforms={'matrix': {'state': 'offline'}}))
        save(self.home.parent / 'red' / 'gateway_state.json', dict(gateway_state='wrong-profile'))

    def test_places_use_only_the_selected_home_and_visible_session_references(self):
        self.places()
        for page, words in [('inbox', ('blue', 'Nightly', 'unread')), ('signals', ('Review schedule',)),
                            ('artifacts', ('example.pdf', 'write_file')), ('bots', ('blue', 'matrix', 'stale')),
                            ('places', ('Nightly', 'Review schedule', 'example.pdf', 'Kanban', 'matrix'))]:
            text = self.observe(page)
            for word in words:
                self.assertIn(word, text)
            for hidden in ('private preview', 'private tool body', '/never/open', 'not-ours', 'inactive.pdf',
                           'wrong-profile'):
                self.assertNotIn(hidden, text)

    def test_workspace_has_both_saved_branches_decisions_and_native_evidence_without_git(self):
        self.places()
        self.dag(checked=True)
        key = pair_key(self.paths, self.link.scope, 'chat', 'guest')
        peer = Board(self.paths, key, 'hermes')
        peer.checkpoint({'branch': 'work/blue', 'recent': [{'excerpt': 'private history'}]})
        replace(peer, actor='antigravity').checkpoint({'branch': 'work/green'})
        peer.call('omh_handoff_write', {'revision': 2, 'summary': 'Checkpoint', 'decisions': 'Use SQLite'})
        with patch('subprocess.Popen', side_effect=AssertionError('dashboard must not run a command')):
            text = self.observe('workspace')
        for item in ('work/blue', 'work/green', 'Use SQLite', 'example.pdf', 'release', 'unit', 'observed',
                     'Agents', 'Persistent', 'Kanban'):
            self.assertIn(item, text)
        self.assertNotIn('private history', text)
        self.assertIn('checkpoint', text.lower())

    def test_bounded_safe_output_and_no_credential_like_text(self):
        path = self.board()
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE tasks SET title=? WHERE id='t-1234'", ('Check\x1b]52;c;hidden\a\n\u202eText',))
            db.execute("UPDATE tasks SET title=?, session_id='chat' WHERE id='t-1235'", ('sk-' + 'abcdefABCDEF012345' * 3,))
            db.executemany("INSERT INTO tasks(id,title,status,session_id) VALUES (?,?,?,'chat')",
                           [(f't-{i}', 'Z' * 600, 'ready') for i in range(2000, 2300)])
        text = self.observe('kanban')
        self.assertIn('Check', text)
        self.assertNotIn('hidden', text)
        self.assertNotIn('abcdefABCDEF', text)
        self.assertIn('t-2299', self.observe('kanban', 't-2299'))

    def test_pages_do_not_create_sidecars_visits_locks_or_preferences(self):
        self.places()
        self.board()
        self.dag()
        with closing(sqlite3.connect(self.state)) as db:
            self.assertEqual(db.execute('pragma journal_mode=WAL').fetchone()[0], 'wal')
        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in self.root.rglob('*')}
        before = snapshot()
        with patch('subprocess.Popen', side_effect=AssertionError('unexpected child')):
            for page in PAGES:
                self.assertTrue(self.observe(page))
        self.assertEqual(before, snapshot())

    def test_missing_corrupt_and_linked_sources_never_leak_or_fall_back(self):
        for page in PAGES:
            self.assertRegex(self.observe(page).lower(), r'unavailable|missing|no .*record|not observed')
        self.dag()
        outside = self.root / 'elsewhere'
        (self.omh / 'runtime').rename(outside)
        (self.omh / 'runtime').symlink_to(outside, target_is_directory=True)
        self.assertNotIn('Compile', self.observe('dag'))
        self.places()
        other = self.root / 'another.db'
        self.state.rename(other)
        self.state.symlink_to(other)
        self.assertNotIn('example.pdf', self.observe('artifacts'))
        self.state.unlink()
        self.state.write_bytes(b'bad database')
        self.assertIn('unavailable', self.observe('inbox').lower())
