"""Saved, read-only projections in the paired terminal, against disposable stores."""
from __future__ import annotations

from contextlib import closing
from dataclasses import replace
import json
import os
from pathlib import Path
import sqlite3
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_tui_agent_observe as fixtures


def setUpModule():
    # Same private homes and real producers as the dashboard contract tests.
    fixtures.setUpModule()
    global records
    from omh.tui import agent_observe as records


class RecordTests(unittest.TestCase):
    setUp = fixtures.ObserveTests.setUp
    sessions = fixtures.ObserveTests.sessions
    projects = fixtures.ObserveTests.projects
    places = fixtures.ObserveTests.places
    board = fixtures.ObserveTests.board
    dag = fixtures.ObserveTests.dag
    observe = fixtures.ObserveTests.observe

    def snapshot(self):
        return {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in self.root.rglob('*')}

    def previews(self, kind):
        entries = records.details(self.link, kind)
        self.assertIsInstance(entries, list)
        self.assertTrue(0 < len(entries) <= 200)
        found = {}
        for label, rows in entries:
            self.assertNotIn(label, found)
            self.assertIsInstance(rows, list)
            self.assertTrue(0 < len(rows) <= 200)
            self.assertTrue(all(0 < len(s) <= 320 and s.isprintable() for s in (label, *rows)))
            found[label] = '\n'.join(rows)
        return found

    def test_windows_short_directory_spelling_is_not_a_link(self):
        # GetFinalPathNameByHandle expands 8.3 names. lstat still reports ordinary directories.
        home = self.root / 'RUNNER~1' / 'profiles' / 'blue'
        fixtures.save(home / 'cron' / 'suggestions.json', [{'id': 's1', 'title': 'Inspect schedule'}])
        link = fixtures.Link(fixtures.OmhPaths(self.omh, home), self.cwd, sync=True)
        link.bind('chat', 'guest')
        resolve = Path.resolve

        def expanded(path, *args, **kwargs):
            return Path(str(resolve(path, *args, **kwargs)).replace('RUNNER~1', 'runneradmin'))

        with patch.object(Path, 'resolve', expanded):
            self.assertNotEqual(home, home.resolve())
            self.assertIn('Inspect schedule', self.observe('signals', link=link))

    def test_reparse_directory_leaf_and_linked_ancestor_still_fail_closed(self):
        self.places()
        self.assertIn('example.pdf', self.observe('artifacts'))
        lstat = Path.lstat
        for target in (self.home.parent, self.state):
            def marked(path):
                info = lstat(path)
                if path != target:
                    return info
                return SimpleNamespace(st_mode=info.st_mode, st_nlink=info.st_nlink, st_dev=info.st_dev,
                                       st_ino=info.st_ino, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)

            with self.subTest(target=target.name), patch.object(Path, 'lstat', marked):
                self.assertNotIn('example.pdf', self.observe('artifacts'))
        original = self.home / 'cron'
        moved = self.root / 'elsewhere'
        original.rename(moved)
        original.symlink_to(moved, target_is_directory=True)
        self.assertNotIn('Review schedule', self.observe('signals'))

    def test_watches_are_profile_local_scheduled_health_not_monitor_output(self):
        self.sessions()
        cron = self.home / 'cron'
        path = cron / 'jobs.json'
        fixtures.save(path, {'jobs': [
            dict(id='lint', name='Build watch', schedule={'expr': '*/15 * * * *'}, last_status='ok',
                 last_run_at=self.now, next_run_at=self.now + 900, prompt='private prompt', deliver='private route'),
            dict(id='retry', name='Retry', schedule_display='0 8 * * *', last_status='error',
                 failure_streak=1, next_run_at=self.now + 600, last_error='private failure'),
            dict(id='off', name='On hold', enabled=False, paused_reason='private reason'),
            dict(id='new', name='Unmeasured'),
            dict(id='bad', name='Foreign project', project_id='elsewhere'),
            dict(id='outside', name='Foreign folder', cwd=str(self.root)),
            dict(id='unrelated', name='Foreign session', session_id='other'),
            dict(id='../trick', name='Invalid watch'),
        ]})
        fixtures.save(self.home.parent / 'red' / 'cron' / 'jobs.json', {'jobs': [dict(id='foreign-profile')]})
        with closing(sqlite3.connect(cron / 'executions.db')) as db, db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE executions(id, job_id, status, finished_at, error)')
            db.execute("INSERT INTO executions VALUES (1, 'lint', 'failed', ?, 'private error')", (self.now,))
        before = self.snapshot()
        with patch('subprocess.Popen', side_effect=AssertionError('no commands')), \
             patch('omh.maintenance.cron_proof.cron_proof_payload', side_effect=AssertionError('no other profiles')), \
             patch('omh.maintenance.cron_proof._read_monitor_signal', side_effect=AssertionError('no output files')):
            text = self.observe('watches')
            for word in ('blue', 'Build watch', 'every 15 min', 'Needs your action', 'failed', 'next',
                         'Retrying', '08:00', 'Paused', 'Unmeasured', 'No recorded runs'):
                self.assertIn(word, text)
            for hidden in ('private', 'foreign-profile', 'Foreign', 'Invalid watch'):
                self.assertNotIn(hidden, text)
            self.assertNotIn('Build watch', self.observe('watches', 'Unmeasured'))
            self.assertIn('Build watch', self.observe('places'))
        self.assertEqual(before, self.snapshot())
        path.write_text('{', encoding='utf-8')
        self.assertIn('unavailable', self.observe('watches').lower())
        path.unlink()
        path.symlink_to(self.home.parent / 'red' / 'cron' / 'jobs.json')
        self.assertNotIn('foreign-profile', self.observe('watches'))

    def test_inbox_pairs_decisions_and_blocked_questions_without_dialogue_or_grant_writes(self):
        key = fixtures.pair_key(self.paths, self.link.scope, 'chat', 'guest')
        peer = fixtures.Board(self.paths, key, 'antigravity')
        peer.checkpoint({'recent': [{'role': 'user', 'excerpt': 'private dialogue?'}]})
        peer.call('omh_plan_upsert', dict(revision=1, goal='Ship', steps=['Review', 'Pack']))
        peer.call('omh_plan_step_update', dict(revision=2, step=1, status='blocked', note='Who reviews？'))
        peer.call('omh_plan_step_update', dict(revision=3, step=2, status='done', note='Already answered?'))
        peer.call('omh_task_create', dict(revision=4, title='Build'))
        peer.call('omh_task_claim', dict(revision=5, task=1))
        peer.call('omh_task_update', dict(revision=6, task=1, status='blocked', note='Which compiler?'))
        peer.call('omh_handoff_write', dict(revision=7, summary='private summary', next='Which target?',
                                            decisions='Use SQLite'))
        before = self.snapshot()
        text = self.observe('inbox')  # earlier than the first Hermes state.db write
        for word in ('Use SQLite', 'antigravity', 'Which target?', 'Who reviews？', 'Which compiler?', 'r8'):
            self.assertIn(word, text)
        for hidden in ('private', 'Already answered'):
            self.assertNotIn(hidden, text)
        self.assertEqual(before, self.snapshot())
        self.places()
        self.assertIn('Nightly', self.observe('inbox'))
        self.assertIn('Use SQLite', self.observe('inbox', 'sqlite'))
        self.assertNotIn('Use SQLite', self.observe('inbox', link=replace(self.link, account='another')))
        peer.call('omh_handoff_write', dict(revision=8, summary='Replaced'))
        self.assertNotIn('Use SQLite', self.observe('inbox'))

    def test_inbox_only_show_typed_active_notification_metadata_for_paired_chat(self):
        self.places()
        with closing(sqlite3.connect(self.state)) as db, db:
            db.executescript('ALTER TABLE messages ADD display_kind; ALTER TABLE messages ADD display_metadata;')
            db.executemany('INSERT INTO messages(id,session_id,role,display_kind,display_metadata,active,content) '
                           "VALUES (?,?,?,?,?,?,'private notice')", [
                (10, 'chat', 'user', 'internal_notification', '{"display_text":"private title"}', 1),
                (11, 'chat', 'user', 'process_complete', None, 1),
                (12, 'other', 'user', 'internal_notification', None, 1),
                (13, 'chat', 'user', 'process_complete', None, 0),
                (14, 'chat', 'assistant', 'internal_notification', None, 1),
                (15, 'chat', 'user', 'internal_notification', '{"model_only":true}', 1),
                (16, 'chat', 'user', 'not_a_notification', None, 1),
            ])
        text = self.observe('inbox')
        for shown in ('Notification', '#10', '#11', 'Nightly'):
            self.assertIn(shown, text)
        for hidden in ('private', '#12', '#13', '#14', '#15', '#16'):
            self.assertNotIn(hidden, text)

    def test_persistent_checkpoint_budgets_history_and_saved_not_live_evidence(self):
        self.sessions()
        with closing(sqlite3.connect(self.state)) as db:
            db.execute('PRAGMA journal_mode=WAL')
        mode = fixtures.Persistent(self.omh, self.home, 'chat')
        mode.command('start', 'private objective')
        path = fixtures.state_path(self.omh, self.home, 'chat')
        data = json.loads(path.read_text(encoding='utf-8'))
        data.update(errors=1, stalls=2, runs=['release'], history=[dict(run='release', session='chat')],
                    code=True, last_write=data['started'], private_note='private body')
        fixtures.save(path, data)
        before = self.snapshot()
        text = self.observe('persistent')
        self.assertEqual(before, self.snapshot())
        for word in ('checkpoint', 'active', '1/50', '1/3 errors', '2/3 stalls', 'release', 'not verified'):
            self.assertIn(word, text)
        self.assertNotIn('private', text)
        self.assertNotIn(data['objective'], text)
        data['history'][0]['session'] = 'other'
        fixtures.save(path, data)
        self.assertNotIn('release', self.observe('persistent'))

    def test_dag_progress_and_stable_node_views_across_reload_and_compression(self):
        self.sessions()
        self.dag('outside', root=self.root)
        self.dag('unrelated', owner='other')
        self.dag('release')
        self.assertIn('1/2 done', self.observe('dag', 'runs'))
        initial = self.previews('dag')
        self.assertEqual(len(initial), 2)
        node = next(label for label in initial if 'release/verify' in label)
        for word in ('ready', 'depends on build', 'attempt count 0'):
            self.assertIn(word, initial[node])
        self.dag('release', checked=True)
        updated = self.previews('dag')
        self.assertEqual(initial.keys(), updated.keys())
        self.assertIn('accepted', updated[node])
        self.assertIn('2/2 done', self.observe('dag'))
        self.assertIn('criteria met', self.observe('dag', 'runs'))
        for hidden in ('private prompt', 'not-for-display', 'outside', 'unrelated'):
            self.assertNotIn(hidden, str(updated))
        with closing(sqlite3.connect(self.state)) as db, db:
            db.execute("INSERT INTO sessions(id, source, cwd, ended_at, end_reason) VALUES ('earlier', 'tui', ?, 1, 'compression')",
                       (str(self.cwd),))
            db.execute("UPDATE sessions SET parent_session_id='earlier' WHERE id='chat'")
        self.dag('release', owner='earlier')
        self.assertEqual(len(self.previews('dag')), 4)

    def test_kanban_details_retain_scope_current_ticket_and_human_block_reason(self):
        self.sessions()
        self.projects()
        path = self.board()
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript('''ALTER TABLE tasks ADD priority; ALTER TABLE tasks ADD updated_at;
                CREATE TABLE task_events(id INTEGER PRIMARY KEY, task_id, kind, payload);
                INSERT INTO task_events VALUES (1,'t-1234','blocked','{"reason":"Choose target", "junk":"private"}');
                INSERT INTO tasks(id,title,status,project_id,session_id) VALUES ('t-1237','Wrong session','ready','project-x','other');''')
            db.execute("UPDATE tasks SET block_kind='needs_input', priority=4, updated_at=?, body=? WHERE id='t-1234'",
                       (self.now, 'private full ticket'))
        before = self.snapshot()
        found = self.previews('kanban')
        self.assertEqual(len(found), 1)
        label, preview = next(iter(found.items()))
        self.assertIn('team/t-1234', label)
        for detail in ('Check packaging', 'needs you', 'Choose target', 'priority 4', 'blue', 'project-x'):
            self.assertIn(detail, preview)
        self.assertNotIn('private', preview)
        self.assertIn('priority 4', self.observe('kanban'))
        with patch.dict(os.environ, HERMES_KANBAN_TASK='fenced'):
            self.assertEqual(records.details(self.link, 'kanban'), [])
        self.assertEqual(before, self.snapshot())
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("UPDATE tasks SET status='archived' WHERE id='t-1234'")
        self.assertEqual(records.details(self.link, 'kanban'), [])

    def test_artifact_identity_is_not_basename_or_position_and_never_opens_a_reference(self):
        self.places()
        with closing(sqlite3.connect(self.state)) as db, db:
            db.executescript('ALTER TABLE messages ADD display_kind; ALTER TABLE messages ADD display_metadata;')
            db.executemany('INSERT INTO messages(session_id,role,content,display_kind,display_metadata) '
                           "VALUES ('chat','assistant',?,?,?)", [
                ('MEDIA: /first/one.txt\nMEDIA: C:\\second\\one.txt?private', None, None),
                ('MEDIA: /hidden.pdf', 'hidden', None),
                ('MEDIA: /model.pdf', None, '{"model_only":true}'),
                ('MEDIA: /x/.env', None, None),
            ])
        before = self.snapshot()
        hidden = ('private', '/never', 'first', 'second', 'inactive', 'not-ours', 'hidden.pdf', 'model.pdf', '.env')
        text = self.observe('artifacts')
        for word in hidden:
            self.assertNotIn(word, text)
        opened = []
        original = Path.open

        def checked(path, *args, **kwargs):
            opened.append(path.name)
            return original(path, *args, **kwargs)

        with patch.object(Path, 'open', checked), patch('subprocess.Popen', side_effect=AssertionError('not a command')):
            found = self.previews('artifacts')
        self.assertTrue({'example.pdf', 'one.txt', '.env'}.isdisjoint(opened))
        self.assertEqual(before, self.snapshot())
        self.assertEqual(sum('one.txt' in label for label in found), 2)
        for item in ('example.pdf', 'write_file', 'bytes', 'not opened'):
            self.assertIn(item, str(found))
        for word in hidden:
            self.assertNotIn(word, str(found))
        with closing(sqlite3.connect(self.state)) as db, db:
            db.execute("INSERT INTO messages(session_id,role,content) VALUES ('chat','assistant','MEDIA: /new.txt')")
        self.assertTrue(found.keys() < self.previews('artifacts').keys())

    def test_previews_revalidate_pair_and_never_select_another_store(self):
        self.places()
        self.dag()
        self.board()
        before = self.snapshot()
        for kind in ('dag', 'kanban', 'artifacts'):
            self.previews(kind)
            for link in (replace(self.link, sync=False), replace(self.link, detached=True), replace(self.link, cwd=self.root),
                         replace(self.link, agy='different'), replace(self.link, account='different')):
                self.assertEqual(records.details(link, kind), [])
        self.assertEqual(records.details(self.link, '../dag'), [])
        self.assertEqual(before, self.snapshot())
        with closing(sqlite3.connect(self.state)) as db, db:
            db.execute("UPDATE sessions SET hidden=1 WHERE id='chat'")
        for kind in ('dag', 'kanban', 'artifacts'):
            self.assertEqual(records.details(self.link, kind), [])
