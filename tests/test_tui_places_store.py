"""Places store behavior against disposable, stock-shaped Hermes fixtures."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from omh.tui import places_store as store


STAMP = 1_780_000_000
SESSIONS_SCHEMA = """
    CREATE TABLE sessions (
        id TEXT PRIMARY KEY, model_config TEXT, started_at REAL,
        ended_at REAL, last_read_at REAL, end_reason TEXT
    );
    CREATE TABLE messages (
        id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, role TEXT NOT NULL,
        content TEXT, timestamp REAL NOT NULL, active INTEGER NOT NULL DEFAULT 1
    );
"""
ATTACHMENTS_SCHEMA = """
    CREATE TABLE task_attachments (
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, filename TEXT NOT NULL,
        stored_path TEXT NOT NULL, content_type TEXT, size INTEGER NOT NULL DEFAULT 0,
        uploaded_by TEXT, created_at INTEGER NOT NULL
    );
"""


class PlacesStoreTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / 'profile #=%41'
        self.home.mkdir()
        self.db = self.home / 'state.db'

    def seed_inbox(self, conn):
        conn.executescript(SESSIONS_SCHEMA)
        self.add_session(conn, 'inbox')
        conn.commit()

    def add_session(self, conn, sid, *, read_at=None, continued=False, ended_at=None,
                    reason=None, config=None, started_at=STAMP, delivered_at=STAMP):
        if config is None:
            config = json.dumps({
                'cron_inbox': {'job_id': 'daily', 'delivered_at': delivered_at, 'preview': 'report'},
                'cron_inbox_continued': continued,
            })
        conn.execute('INSERT INTO sessions VALUES (?, ?, ?, ?, ?, ?)',
                     (sid, config, started_at, ended_at, read_at, reason))

    def assert_unavailable(self, projection, reason):
        self.assertEqual(projection.source_state.status, 'source_unavailable')
        self.assertEqual(projection.source_state.reason, reason)
        self.assertEqual(projection.items, ())
        self.assertTrue(projection.read_only_fallback)

    def test_quoted_idle_wal_reads_in_mode_ro_without_writes_or_sidecars(self):
        with closing(sqlite3.connect(self.db)) as conn:
            self.assertEqual(conn.execute('PRAGMA journal_mode=WAL').fetchone(), ('wal',))
            self.seed_inbox(conn)
        before = self.db.read_bytes()
        self.assertEqual(set(self.home.iterdir()), {self.db})

        def assert_read_only(*args, **kwargs):
            conn = connect(*args, **kwargs)
            if kwargs.get('immutable'):
                with self.assertRaises(sqlite3.OperationalError) as caught:
                    conn.execute('CREATE TABLE forbidden (id)')
                self.assertEqual(caught.exception.sqlite_errorcode, sqlite3.SQLITE_READONLY)
            self.assertEqual(set(self.home.iterdir()), {self.db})
            return conn

        connect = store.connect_readonly
        with patch.object(store, 'connect_readonly', side_effect=assert_read_only) as opener:
            proj = store.read_inbox_sqlite(self.home)
        self.assertTrue(any(call.kwargs.get('immutable') for call in opener.call_args_list))
        self.assertEqual(proj.source_state.status, 'ok')
        self.assertEqual([item.id for item in proj.items], ['inbox'])
        self.assertEqual(set(self.home.iterdir()), {self.db})
        self.assertEqual(set(self.root.iterdir()), {self.home})
        self.assertEqual(self.db.read_bytes(), before)

    def test_rollback_journal_writer_is_read_through_until_it_locks_readers_out(self):
        journal = Path(f'{self.db}-journal')
        with closing(sqlite3.connect(self.db)) as writer:
            self.seed_inbox(writer)
            writer.execute('BEGIN IMMEDIATE')
            writer.execute('UPDATE sessions SET last_read_at = 0')
            self.assertEqual(set(self.home.iterdir()), {self.db, journal})
            result = store.read_inbox_sqlite(self.home)
            self.assertEqual(result.source_state.status, 'ok')  # not `database_requires_recovery`
            self.assertFalse(result.items[0].unread, 'the last committed value')
            writer.rollback()
            writer.execute('BEGIN EXCLUSIVE')
            writer.execute('UPDATE sessions SET last_read_at = 0')
            self.assert_unavailable(store.read_inbox_sqlite(self.home, timeout=0.01), 'database_locked')
            writer.rollback()
        self.assertEqual(store.read_inbox_sqlite(self.home).source_state.status, 'ok')

    def test_a_crashed_writers_journal_is_refused_and_left_alone(self):
        original = self.root / 'original.db'
        with closing(sqlite3.connect(original)) as writer:
            self.seed_inbox(writer)
            writer.execute('PRAGMA cache_size=1')
            writer.execute('BEGIN IMMEDIATE')
            for number in range(400):
                self.add_session(writer, f'{number}-' + 'x' * 400)
            journal = Path(f'{self.db}-journal')
            self.db.write_bytes(original.read_bytes())
            journal.write_bytes(Path(f'{original}-journal').read_bytes())
            writer.rollback()
        before = {path: path.read_bytes() for path in (self.db, journal)}
        self.assert_unavailable(store.read_inbox_sqlite(self.home), 'database_requires_recovery')
        self.assertEqual({path: path.read_bytes() for path in self.home.iterdir()}, before)

    def test_hostile_text_is_read_in_linear_time(self):
        # Each took seconds at this size before, and four times that at twice it: every blank line, "<" or opening tag was scanned to the end again.
        size = store.MAX_FILE_PREVIEW_BYTES * 2
        start = time.process_time()
        self.assertEqual(store._extract_media_refs('\n' * size + '  MEDIA: /tmp/보고서.png'), ['/tmp/보고서.png'])
        blanks = ' ' * 200_000
        self.assertEqual(store._extract_media_refs(f'MEDIA:{blanks}\r'), [])
        self.assertEqual(store._extract_media_refs(f'MEDIA:{blanks}/tmp/a b.png \r\nMEDIA: /tmp/c.png'),
                         ['/tmp/a b.png', '/tmp/c.png'])
        for unit in ('<', '<script', '<script>', '<style >', '< a'):
            store._html_to_inert_text(unit * (size // len(unit)))
        self.assertLess(time.process_time() - start, 5)

    def test_html_preview_keeps_its_text(self):
        for raw, want in (
            ('<p class="a">안녕 <b>hi</b></p> 1 < 2', '안녕 hi 1 < 2'),
            ('a<SCRIPT src=x>var a = "<b>";</script >b', 'a b'),
            ('a<script>x</script>b<style>y</STYLE>c', 'a b c'),
            ('shown<script>cut off by the preview cap', 'shown'),
            ('shown<script src="cut off', 'shown'),
            ('5 &lt; 6 <> 7', '5 < 6 <> 7'),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(' '.join(store._html_to_inert_text(raw).split()), want)

    def test_a_timestamp_no_float_can_hold_is_no_timestamp(self):
        self.assertIsNone(store.parse_strict_iso_timestamp(10 ** 400))
        (self.home / 'cron').mkdir()
        (self.home / 'cron' / 'suggestions.json').write_text(
            json.dumps([{'id': 'a', 'title': 'A', 'created_at': 10 ** 400}]), encoding='utf-8')
        rows, state = store.read_cron_suggestions(self.home)
        self.assertEqual((state.status, [(row.id, row.created_at) for row in rows]), ('ok', [('a', None)]))

    def test_artifacts_leave_out_sessions_the_picker_hides(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript(SESSIONS_SCHEMA + """
                ALTER TABLE sessions ADD COLUMN source TEXT;
                ALTER TABLE sessions ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0;
                ALTER TABLE sessions ADD COLUMN archived INTEGER NOT NULL DEFAULT 0;
            """)
            for sid, source, hidden, archived, config in (
                ('chat', 'local', 0, 0, None), ('cron-run', 'cron', 0, 0, 'not json'),
                ('hidden', 'local', 1, 0, '{}'), ('archived', 'local', 0, 1, '{}'),
                ('child', 'subagent', 0, 0, '{"_delegate_from": "hidden"}'),
            ):
                conn.execute('INSERT INTO sessions (id, source, hidden, archived, model_config) VALUES (?, ?, ?, ?, ?)',
                             (sid, source, hidden, archived, config))
                for role, content in (('tool', 'output'), ('assistant', 'MEDIA: /tmp/보고서.png')):
                    conn.execute('INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, ?, ?, ?)',
                                 (sid, role, content, STAMP))
            conn.commit()
        entries, state = store.read_transcript_artifacts(self.home)
        self.assertEqual(state.status, 'ok')
        self.assertEqual(sorted((entry.session_id, entry.kind) for entry in entries),
                         [(sid, kind) for sid in ('chat', 'cron-run') for kind in ('tool_output', 'transcript_media')])

    def test_artifacts_leave_out_a_subagents_older_row_without_its_marker(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript(SESSIONS_SCHEMA + 'ALTER TABLE sessions ADD COLUMN created_source TEXT;')
            for sid, created, config in (
                ('chat', 'cli', '{}'), ('unset', None, None), ('worker', 'subagent', '{}'),
                ('worker-no-config', 'subagent', None), ('adopted', 'subagent', '{"_chat_adopted": true}'),
                ('continued', 'subagent', '{"_reset_from": "worker"}'),
            ):
                conn.execute('INSERT INTO sessions (id, created_source, model_config) VALUES (?, ?, ?)',
                             (sid, created, config))
                conn.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?, 'tool', 'output', ?)",
                             (sid, STAMP))
            conn.commit()
        entries, state = store.read_transcript_artifacts(self.home)
        self.assertEqual(state.status, 'ok')
        # A row the person switched onto, or continued with /new, is their own chat.
        self.assertEqual({entry.session_id for entry in entries}, {'chat', 'unset', 'adopted', 'continued'})

    def test_tool_output_size_is_the_stored_size_not_the_preview(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript(SESSIONS_SCHEMA)
            self.add_session(conn, 's')
            conn.execute("INSERT INTO messages VALUES (1, 's', 'tool', ?, ?, 1)", ('가' * 50_000, STAMP))
            conn.commit()
        (entry,), _state = store.read_transcript_artifacts(self.home)
        self.assertEqual((entry.size_bytes, entry.preview_truncated), (150_000, True))

    def test_committed_live_wal_rows_are_read_when_both_sidecars_exist(self):
        with closing(sqlite3.connect(self.db)) as writer:
            self.assertEqual(writer.execute('PRAGMA journal_mode=WAL').fetchone(), ('wal',))
            self.seed_inbox(writer)
            expected = {self.db, Path(f'{self.db}-wal'), Path(f'{self.db}-shm')}
            self.assertEqual(set(self.home.iterdir()), expected)
            self.assertEqual([item.id for item in store.read_inbox_sqlite(self.home).items], ['inbox'])
            self.assertEqual(set(self.home.iterdir()), expected)

    def test_wal_exclusive_lock_is_unavailable_until_writer_releases_it(self):
        with closing(sqlite3.connect(self.db)) as writer:
            self.assertEqual(writer.execute('PRAGMA journal_mode=WAL').fetchone(), ('wal',))
            self.seed_inbox(writer)
            writer.execute('BEGIN EXCLUSIVE')
            writer.execute('UPDATE sessions SET last_read_at = 0')
            # Regular WAL writers allow a reader to see the prior committed value.
            result = store.read_inbox_sqlite(self.home)
            self.assertEqual(result.source_state.status, 'ok')
            self.assertFalse(result.items[0].unread)
            writer.rollback()
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute('PRAGMA locking_mode=EXCLUSIVE')
            writer.execute('BEGIN EXCLUSIVE')
            before = set(self.home.iterdir())
            result = store.read_inbox_sqlite(self.home, timeout=0.01)
            self.assertEqual(result.source_state.status, 'source_unavailable')
            self.assertEqual(set(self.home.iterdir()), before)
        self.assertEqual(store.read_inbox_sqlite(self.home).source_state.status, 'ok')

    def test_wal_without_shm_does_not_create_sidecars_or_return_empty_snapshot(self):
        # Copy a live DB and its committed WAL to model a stopped writer with no SHM.
        original = self.root / 'original.db'
        wal = Path(f'{self.db}-wal')
        with closing(sqlite3.connect(original)) as writer:
            self.assertEqual(writer.execute('PRAGMA journal_mode=WAL').fetchone(), ('wal',))
            writer.executescript(SESSIONS_SCHEMA)
            writer.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            self.add_session(writer, 'not-checkpointed')
            writer.commit()
            self.db.write_bytes(original.read_bytes())
            wal.write_bytes(Path(f'{original}-wal').read_bytes())
        before = {path: path.read_bytes() for path in (self.db, wal)}
        projection = store.read_inbox_sqlite(self.home)
        self.assertEqual(projection.source_state.status, 'source_unavailable')
        self.assertEqual(set(self.home.iterdir()), set(before))
        self.assertEqual({path: path.read_bytes() for path in before}, before)

    def test_missing_corrupt_and_unstructured_inbox_are_distinct(self):
        missing = store.read_inbox_sqlite(self.home)
        self.assertEqual((missing.source_state.status, missing.source_state.reason), ('absent', 'file_absent'))
        self.assertFalse(self.db.exists())
        self.db.write_bytes(b'not an sqlite database')
        self.assert_unavailable(store.read_inbox_sqlite(self.home), 'database_corrupt')
        self.db.unlink()
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute('CREATE TABLE sessions (something_else TEXT)')
        self.assert_unavailable(store.read_inbox_sqlite(self.home), 'sessions_schema_incompatible')
        with closing(sqlite3.connect(self.db)) as conn:
            conn.execute('DROP TABLE sessions')
            conn.executescript(SESSIONS_SCHEMA)
            for idx, raw in enumerate(('{"cron_inbox":', '["cron_inbox"]', '{"cron_inbox": "raw"}')):
                self.add_session(conn, f'malformed-{idx}', config=raw)
            conn.commit()
        result = store.read_inbox_sqlite(self.home)
        self.assertEqual(result.source_state.status, 'ok')
        self.assertEqual((result.items, result.unread_count), ((), 0))

    def test_sqlite_inbox_unread_matches_hermes_watermarks_and_continued_rule(self):
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript(SESSIONS_SCHEMA)
            self.add_session(conn, 'untracked')
            self.add_session(conn, 'explicitly-unread', read_at=0, delivered_at=STAMP + 10)
            self.add_session(conn, 'equal-watermark', read_at=STAMP)
            self.add_session(conn, 'new-activity', read_at=STAMP)
            self.add_session(conn, 'archived-activity', read_at=STAMP)
            self.add_session(conn, 'started-fallback', started_at=STAMP + 10, read_at=STAMP)
            self.add_session(conn, 'started-is-not-activity', started_at=STAMP + 10, read_at=STAMP)
            self.add_session(conn, 'continued-chat', read_at=STAMP, continued=True)
            self.add_session(conn, 'continued-mark-unread', read_at=0, continued=True)
            self.add_session(conn, 'ended', ended_at=STAMP + 9)
            self.add_session(conn, 'compressed', read_at=0, reason='compression')
            conn.executemany('INSERT INTO messages (session_id, role, timestamp, active) VALUES (?, ?, ?, ?)', [
                ('new-activity', 'assistant', STAMP + 2, 1),
                ('new-activity', 'assistant', 5e246, 1),
                ('new-activity', 'assistant', 'not a timestamp', 1),
                ('archived-activity', 'assistant', STAMP + 2, 0),
                ('started-is-not-activity', 'assistant', STAMP, 1),
                ('continued-chat', 'assistant', STAMP + 2, 1),
            ])
            conn.commit()
        proj = store.read_inbox_sqlite(self.home, profile='test')
        items = {item.id: item for item in proj.items}
        self.assertNotIn('compressed', items)
        self.assertEqual({item.id for item in items.values() if item.unread},
                         {'explicitly-unread', 'new-activity', 'archived-activity', 'started-fallback', 'continued-mark-unread'})
        self.assertFalse(items['continued-chat'].running)
        self.assertFalse(items['ended'].running)
        self.assertTrue(items['untracked'].running)
        self.assertTrue(all(item.profile == 'test' and not item.can_mark_read and not item.can_continue
                            for item in items.values()))
        page = store.read_inbox_sqlite(self.home, limit=1)
        self.assertEqual([item.id for item in page.items], ['explicitly-unread'])
        self.assertEqual(page.unread_count, 5)

    def test_inbox_window_counts_marked_rows_not_incidental_mentions(self):
        with closing(sqlite3.connect(self.db)) as conn:
            self.seed_inbox(conn)
            for idx in range(store.MAX_INBOX_ITEMS):
                self.add_session(conn, f'chat-{idx}', started_at=STAMP + idx + 1,
                                 config='{"description":"cron_inbox"}')
            conn.commit()
        self.assertEqual([item.id for item in store.read_inbox_sqlite(self.home).items], ['inbox'])

    def test_signals_keep_execution_ids_and_reject_unstructured_suggestions(self):
        cron = self.home / 'cron'
        self.assertEqual(store.read_cron_suggestions(self.home)[1].status, 'absent')
        cron.mkdir()
        (cron / 'suggestions.json').write_text('{"unexpected": []}', encoding='utf-8')
        suggestions, status = store.read_cron_suggestions(self.home)
        self.assertEqual((suggestions, status.status), ((), 'source_unavailable'))
        with closing(sqlite3.connect(cron / 'executions.db')) as conn:
            conn.execute('CREATE TABLE executions (id TEXT, job_id TEXT, status TEXT, started_at TEXT, error TEXT)')
            conn.executemany('INSERT INTO executions VALUES (?, ?, ?, ?, ?)', [
                ('first', 'daily', 'failed', '2026-05-28T12:00:00Z', '\x1b[31msame\x1b[0m'),
                ('second', 'daily', 'failed', '2026-05-28T14:00:00+02:00', 'same'),
                ('damaged', 'daily', 'failed', '2026-05-28T24:00:00Z', 'same'),
            ])
            conn.commit()
        executions, status = store.read_cron_executions(self.home)
        self.assertEqual(status.status, 'ok')
        by_id = {record.execution_id: record for record in executions}
        self.assertEqual(set(by_id), {'first', 'second', 'damaged'})
        self.assertIsNotNone(by_id['first'].started_at)
        self.assertEqual(by_id['first'].started_at, by_id['second'].started_at)
        self.assertIsNone(by_id['damaged'].started_at)
        self.assertEqual({record.error for record in executions}, {'same'})

    def test_rpc_inbox_preserves_gateway_badge_and_rejects_missing_list(self):
        bad = store.parse_inbox_rpc_result({'unexpected': []})
        self.assertEqual(bad.source_state.status, 'source_unavailable')
        good = store.parse_inbox_rpc_result({'items': [None, {
            'session_id': 'remote', 'unread': False, 'running': True, 'preview': '\x1b[31mhello\x1b[0m',
        }], 'unread_count': 9})
        self.assertEqual(good.source_state.status, 'ok')
        self.assertEqual(good.unread_count, 9)
        self.assertEqual(len(good.items), 1)
        item, = good.items
        self.assertEqual(item.preview, 'hello')
        self.assertFalse(item.unread)
        self.assertTrue(item.running)
        self.assertTrue(item.can_mark_read)

    def kanban_entries(self, rows, *, db=None):
        with closing(sqlite3.connect(db or (self.home / 'kanban.db'))) as conn:
            conn.executescript(ATTACHMENTS_SCHEMA)
            conn.executemany('''INSERT INTO task_attachments
                (task_id, filename, stored_path, content_type, size, created_at)
                VALUES ('task-1', ?, ?, 'text/plain', ?, ?)''', rows)
            conn.commit()
        items, status = store.read_kanban_attachments(self.home)
        self.assertEqual(status.status, 'ok')
        return {item.title: item for item in items}

    def test_attachment_cap_checks_metadata_and_actual_file_at_boundary(self):
        blobs = self.home / 'kanban' / 'attachments' / 'task-1'
        blobs.mkdir(parents=True)
        small = blobs / 'small.txt'
        small.write_text('safe text', encoding='utf-8')
        large = blobs / 'large.txt'
        with large.open('wb') as handle:
            handle.truncate(25 * 1024 * 1024 + 1)
        entries = self.kanban_entries([
            ('at-limit.txt', str(small), 25 * 1024 * 1024, STAMP),
            ('metadata-too-large.txt', str(small), 25 * 1024 * 1024 + 1, STAMP),
            ('actual-too-large.txt', str(large), 1, STAMP),
        ])
        self.assertEqual(entries['at-limit.txt'].preview_text, 'safe text')
        self.assertFalse(entries['at-limit.txt'].oversized)
        for name in ('metadata-too-large.txt', 'actual-too-large.txt'):
            with self.subTest(name=name):
                self.assertTrue(entries[name].oversized)
                self.assertIn('25 MiB', entries[name].preview_text)
                self.assertNotIn('safe text', entries[name].preview_text)

    def test_attachment_paths_cannot_escape_attachment_storage(self):
        blobs = self.home / 'kanban' / 'attachments' / 'task-1'
        blobs.mkdir(parents=True)
        secret = self.home / 'private.txt'
        secret.write_text('do not expose this', encoding='utf-8')
        sibling = self.home / 'kanban' / 'private.txt'
        sibling.write_text('not an attachment', encoding='utf-8')
        (blobs / 'link.txt').symlink_to(secret)
        (blobs / 'linked-dir').symlink_to(self.home, target_is_directory=True)
        safe = blobs / 'safe.txt'
        safe.write_text('safe', encoding='utf-8')
        paths = {
            'absolute.txt': str(secret), 'parent.txt': 'kanban/../private.txt',
            'sibling.txt': str(sibling), 'link.txt': str(blobs / 'link.txt'),
            'linked-dir.txt': str(blobs / 'linked-dir' / 'private.txt'),
            'safe.txt': 'kanban/attachments/task-1/safe.txt',
        }
        entries = self.kanban_entries([(name, path, 16, STAMP) for name, path in paths.items()])
        self.assertEqual(entries['safe.txt'].preview_text, 'safe')
        for name in paths.keys() - {'safe.txt'}:
            with self.subTest(name=name):
                self.assertEqual(entries[name].preview_text, '')

    def test_named_board_previews_its_own_attachments_only(self):
        board = self.home / 'kanban' / 'boards' / 'work'
        own = board / 'attachments' / 'task-1' / 'own.txt'
        foreign = self.home / 'kanban' / 'attachments' / 'task-1' / 'foreign.txt'
        for path in (own, foreign):
            path.parent.mkdir(parents=True)
            path.write_text(path.stem, encoding='utf-8')
        entries = self.kanban_entries([
            ('own.txt', str(own), 3, STAMP),
            ('foreign.txt', str(foreign), 7, STAMP),
        ], db=board / 'kanban.db')
        self.assertEqual(entries['own.txt'].preview_text, 'own')
        self.assertEqual(entries['foreign.txt'].preview_text, '')

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'requires POSIX FIFO')
    def test_attachment_special_file_is_not_opened(self):
        blobs = self.home / 'kanban' / 'attachments' / 'task-1'
        blobs.mkdir(parents=True)
        fifo = blobs / 'special.txt'
        os.mkfifo(fifo)
        # Intercept an attempted open rather than risk a hanging regression test.
        original_open = Path.open

        def refuse_fifo(path, *args, **kwargs):
            self.assertNotEqual(path, fifo)
            return original_open(path, *args, **kwargs)

        with patch.object(Path, 'open', refuse_fifo):
            entries = self.kanban_entries([('special.txt', str(fifo), 0, STAMP)])
        self.assertEqual(entries['special.txt'].preview_text, '')

    def test_inert_text_strips_control_strings_before_counting_visible_lines(self):
        dirty = ('\x1b[31m紅字\x1b[0m\x9b2J\x00\u202e\r\n'
                 '\x1b]8;;hidden\nURI\x1b\\link\x1b]8;;\x07'
                 '\x1b_Gkitty\x1b\\!')
        self.assertEqual(store.sanitize_inert_text(dirty, max_lines=2), ('紅字\nlink!', False))
        self.assertEqual(store.sanitize_inline(dirty), '紅字 link!')

    def test_visible_text_bounds_and_exact_limit(self):
        self.assertEqual((store.MAX_TEXT, store.MAX_LINES), (4096, 40))
        for size in (store.MAX_TEXT, store.MAX_TEXT + 1):
            with self.subTest(size=size):
                self.assertEqual(store.sanitize_inert_text('界' * size),
                                 ('界' * store.MAX_TEXT, size > store.MAX_TEXT))
        limit = '\n'.join(f'line {i}' for i in range(store.MAX_LINES))
        self.assertEqual(store.sanitize_inert_text(limit), (limit, False))
        self.assertEqual(store.sanitize_inert_text(limit + '\nlast'), (limit, True))

    def test_scope_resolves_and_reports_inode_replacement_topology_and_epoch(self):
        profiles = self.home / 'profiles'
        named = profiles / 'work'
        named.mkdir(parents=True)
        scope = {'profile': 'work', 'profile_subdir': True, 'principal': 'operator',
                 'connection_epoch': 'epoch-1'}
        valid = store.inspect_canonical_scope(self.home, **scope)
        self.assertTrue(valid.ok)
        self.assertEqual((valid.resolved_root, valid.principal, valid.connection_epoch),
                         (named, 'operator', 'epoch-1'))
        self.assertEqual(store.inspect_canonical_scope(named, profile='work').resolved_root, named)
        self.assertEqual(store.inspect_canonical_scope(named, profile='other').outcome, 'INVALID')
        tombstones = profiles / '.deleted'
        tombstones.mkdir()
        (tombstones / 'work').symlink_to(self.root / 'gone')
        self.assertEqual(store.inspect_canonical_scope(self.home, **scope).outcome, 'ABSENT')
        (tombstones / 'work').unlink()
        moved = named.rename(profiles / 'previous')
        named.mkdir()
        replaced = store.inspect_canonical_scope(self.home, expected_inode=valid.root_inode, **scope)
        self.assertEqual(replaced.outcome, 'REPLACED')
        self.assertFalse(replaced.ok)
        self.assertNotEqual(replaced.root_inode, valid.root_inode)
        rotated = store.inspect_canonical_scope(self.home, expected_epoch='epoch-0', **scope)
        self.assertEqual(rotated.outcome, 'ROTATED')
        named.rmdir()
        named.symlink_to(moved, target_is_directory=True)
        self.assertEqual(store.inspect_canonical_scope(self.home, **scope).outcome, 'INVALID')
        self.assertEqual(store.inspect_canonical_scope(named, profile='work').outcome, 'INVALID')

    def test_scope_fails_closed_for_missing_invalid_unreadable_and_deleted_roots(self):
        regular_file = self.root / 'file'
        regular_file.touch()
        for home, kwargs, expected in (
            (None, {}, 'UNAVAILABLE'), (self.root / 'missing', {}, 'ABSENT'),
            (regular_file, {}, 'INVALID'), (self.home, {'profile': '../elsewhere'}, 'INVALID'),
            (self.home, {'profile': ' work ', 'profile_subdir': True}, 'INVALID'),
        ):
            with self.subTest(home=home, kwargs=kwargs):
                verdict = store.inspect_canonical_scope(home, **kwargs)
                self.assertEqual(verdict.outcome, expected)
                self.assertFalse(verdict.ok)
                self.assertIsNone(verdict.resolved_root)
        with patch.object(store.os, 'stat', side_effect=PermissionError):
            self.assertEqual(store.inspect_canonical_scope(self.home).outcome, 'UNAVAILABLE')
        (self.home / '.deleted').symlink_to(self.root / 'missing')
        self.assertEqual(store.inspect_canonical_scope(self.home).outcome, 'ABSENT')

    def test_failed_sources_never_appear_empty_and_media_mime_is_guessed(self):
        # 1. Valid empty default kanban.db + corrupt board DB -> source_unavailable (never ok/empty).
        h1 = self.root / 'h1'
        h1.mkdir()
        with closing(sqlite3.connect(h1 / 'kanban.db')) as conn, conn:
            conn.execute('CREATE TABLE task_attachments (id TEXT, task_id TEXT, filename TEXT, stored_path TEXT)')
        broken_board = h1 / 'kanban' / 'boards' / 'broken'
        broken_board.mkdir(parents=True)
        (broken_board / 'kanban.db').write_text('not a sqlite db', encoding='utf-8')
        items, state = store.read_kanban_attachments(h1)
        self.assertEqual(items, ())
        self.assertEqual(state.status, 'source_unavailable')
        self.assertTrue(state.reason)

        # 2. Symlinked kanban.db -> source_unavailable / symlink_rejected (never absent).
        h2 = self.root / 'h2'
        h2.mkdir()
        (h2 / 'kanban.db').symlink_to(h1 / 'kanban.db')
        items, state = store.read_kanban_attachments(h2)
        self.assertEqual(items, ())
        self.assertEqual((state.status, state.reason), ('source_unavailable', 'symlink_rejected'))

        # 3. Truncated Conduit meta.json -> source_unavailable (never ok/empty).
        h3 = self.root / 'h3'
        bad_page = h3 / 'conduit-pages' / 'broken'
        bad_page.mkdir(parents=True)
        (bad_page / 'meta.json').write_text('{truncated', encoding='utf-8')
        items, state = store.read_conduit_pages(h3)
        self.assertEqual(items, ())
        self.assertEqual((state.status, state.reason), ('source_unavailable', 'malformed_conduit_meta'))

        # 4. Named profile + shared root attachment id 1 -> distinct IDs.
        h4 = self.root / 'h4'
        work = h4 / 'profiles' / 'work'
        work.mkdir(parents=True)
        for db, fname in ((h4 / 'kanban.db', 'shared.png'), (work / 'kanban.db', 'local.png')):
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute(
                    'CREATE TABLE task_attachments (id TEXT, task_id TEXT, filename TEXT, stored_path TEXT, content_type TEXT)'
                )
                conn.execute("INSERT INTO task_attachments VALUES ('1', 't1', ?, '', NULL)", (fname,))
        items, state = store.read_kanban_attachments(work, profile='work')
        self.assertEqual(state.status, 'ok')
        self.assertEqual({e.id for e in items}, {'kanban:default:1', 'kanban:shared:default:1'})
        # 6. Kanban NULL content_type and transcript MEDIA .png both guess image/png.
        self.assertTrue(all(e.content_type == 'image/png' for e in items))
        with closing(sqlite3.connect(h4 / 'state.db')) as conn, conn:
            conn.execute('CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT)')
            conn.execute("INSERT INTO messages VALUES (1, 's1', 'assistant', 'MEDIA: /tmp/shot.png')")
            conn.execute('CREATE TABLE sessions (id TEXT PRIMARY KEY)')
            conn.execute("INSERT INTO sessions VALUES ('s1')")
        t_items, t_state = store.read_transcript_artifacts(h4)
        self.assertEqual(t_state.status, 'ok')
        self.assertEqual(t_items[0].content_type, 'image/png')

        # 5. Conduit pages cap keeps newest updated_at even when sorted last by directory name.
        h5 = self.root / 'h5'
        for name, ts in (('a-old', '2026-01-01T00:00:00+00:00'),
                         ('b-mid', '2026-06-01T00:00:00+00:00'),
                         ('z-newest', '2026-12-23T12:00:00+00:00')):
            pdir = h5 / 'conduit-pages' / name
            pdir.mkdir(parents=True)
            (pdir / 'meta.json').write_text(
                json.dumps({'id': name, 'title': name, 'current': 1, 'updated_at': ts}), encoding='utf-8'
            )
            (pdir / 'v1.html').write_text(f'<p>{name}</p>', encoding='utf-8')
        pages, p_state = store.read_conduit_pages(h5, limit=2)
        self.assertEqual(p_state.status, 'ok')
        self.assertEqual([p.title for p in pages], ['z-newest', 'b-mid'])

    def test_signals_drop_old_failures_of_removed_and_paused_jobs(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / 'cron').mkdir()
            jobs = [{'id': 'live', 'enabled': True}, {'id': 'paused', 'enabled': False, 'state': 'paused'},
                    {'id': 'once', 'enabled': False, 'state': 'completed'}]
            with closing(sqlite3.connect(home / 'cron' / 'executions.db')) as conn, conn:
                conn.execute('CREATE TABLE cron_incidents (id TEXT, job_id TEXT, error_sig TEXT, state TEXT)')
                conn.execute('CREATE TABLE executions (id TEXT, job_id TEXT, status TEXT)')
                for job in ('live', 'paused', 'once', 'removed'):
                    conn.execute('INSERT INTO cron_incidents VALUES (?, ?, ?, ?)', (job, job, 'sig', 'detected'))
                    conn.execute('INSERT INTO executions VALUES (?, ?, ?)', (job, job, 'failed'))
            everything = {'live', 'paused', 'once', 'removed'}
            self.assertEqual({row.job_id for row in store.read_signals_local(home).incidents}, everything, 'no job list, nothing hidden')
            (home / 'cron' / 'jobs.json').write_text(json.dumps({'jobs': jobs}), encoding='utf-8')
            signals = store.read_signals_local(home)
            self.assertEqual({row.job_id for row in signals.incidents}, {'live', 'once'})
            self.assertEqual({row.job_id for row in signals.executions}, {'live', 'once'})

    def test_cut_watch_summary_is_marked(self):
        jobs = [{'id': name, 'name': name, 'subtext': 'x' * size} for name, size in (('fits', 240), ('cut', 241))]
        view = {'profiles': [{'profile': 'default', 'state': 'ok', 'jobs': jobs}]}
        with patch.object(store, 'cron_proof_payload', return_value={}), \
                patch.object(store, 'build_watches_view', return_value=view):
            watches, _ = store.read_watches_signals(self.home)
        self.assertEqual([w.summary for w in watches], ['x' * 240, 'x' * 239 + '\u2026'])


if __name__ == '__main__':
    unittest.main()
