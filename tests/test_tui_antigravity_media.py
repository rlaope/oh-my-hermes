"""Local Antigravity picker and prompt blocks, using disposable files only."""
from __future__ import annotations

from base64 import b64encode
from contextlib import contextmanager, nullcontext
from dataclasses import replace
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from omh.quality import working_tree_fingerprint_windows as windows
from omh.tui import antigravity_media as media


PDF = b'%PDF-1.7\n%\xe2\xe3\xcf\xd3\n%%EOF\n'
MP4 = b'\x00\x00\x00\x14ftypisom\x00\x00\x02\x00mp42'
WAVE = b'RIFF\x10\0\0\0WAVEfmt \xff\0\0\0data'


class MediaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.cwd = self.base / 'workspace'
        self.other = self.base / 'extra'
        self.cwd.mkdir()
        self.other.mkdir()
        self.roots = (self.cwd,)

    def write(self, name, data=b'hello'):
        path = self.cwd / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def read(self, path, *, embedded=True, audio=True):
        return media.read_attachment(self.roots, path, embedded=embedded, audio=audio)

    def test_explicit_root_can_be_relative_or_an_absolute_second_directory(self):
        local = self.cwd / 'local docs'
        local.mkdir()
        self.assertEqual(media.validate_root(self.cwd, './local docs'), local)
        self.assertEqual(media.validate_root(self.cwd, str(self.other)), self.other)

    def test_windows_root_expands_short_names_only_after_checking_both_paths(self):
        # Keep the real directory walk. Only the short spelling and reparse bit are synthetic.
        short = self.cwd / 'LOCALD~1'
        long = self.cwd / 'local docs'
        long.mkdir()
        private = self.cwd / 'secrets' / 'docs'
        lstat = Path.lstat
        seen = []
        reparse = None

        def observe(path):
            seen.append(path)
            if path == reparse:
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            return lstat(long if path == short else path)

        with patch.object(media, 'os', SimpleNamespace(name='nt', path=os.path)), \
                patch.object(Path, 'lstat', observe), patch.object(Path, 'resolve', return_value=long) as expand:
            self.assertEqual(media.validate_root(self.cwd, short.name), long)
            self.assertIn(short, seen)
            self.assertIn(long, seen)
            expand.reset_mock()
            reparse = short
            with self.assertRaises(ValueError):
                media.validate_root(self.cwd, short.name)
            expand.assert_not_called()
            reparse = long
            with self.assertRaises(ValueError):
                media.validate_root(self.cwd, short.name)
            reparse = None
            expand.return_value = private
            with self.assertRaises(ValueError):
                media.validate_root(self.cwd, short.name)
            self.assertNotIn(private.parent, seen)
            expand.return_value = self.other
            with self.assertRaises(ValueError):
                media.validate_root(self.cwd, short.name)

    def test_only_safe_existing_local_directories_can_be_added(self):
        (self.cwd / 'file.md').write_text('ok', encoding='utf-8')
        for name in ('.git/data', '.ssh', 'secrets/archive'):
            (self.cwd / name).mkdir(parents=True)
        for path in ('', None, 'missing', 'file.md', '../extra', 'file:///tmp', '//host/share',
                     self.cwd.anchor, str(self.cwd / '.git/data'), '.ssh', 'secrets/archive', 'bad\x00name'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                media.validate_root(self.cwd, path)

    @unittest.skipIf(os.name == 'nt', 'Creating symlinks can require additional privileges')
    def test_an_added_root_cannot_be_or_traverse_a_link(self):
        (self.other / 'docs').mkdir()
        (self.cwd / 'alias').symlink_to(self.other, target_is_directory=True)
        for name in ('alias', 'alias/docs'):
            with self.subTest(path=name), self.assertRaises(ValueError):
                media.validate_root(self.cwd, name)

    def test_text_is_an_immutable_utf8_snapshot_with_a_file_uri_and_byte_size(self):
        source = 'Résumé #1\r\n한글\n'
        path = self.write('docs/notes #1.md', source.encode())
        item = self.read('docs/notes #1.md', audio=False)
        self.assertIsInstance(item, media.Attachment)
        self.assertEqual(item.label, 'docs/notes #1.md')
        self.assertEqual(item.size, len(source.encode()))
        self.assertNotIn('Résumé', repr(item))
        with self.assertRaises(AttributeError):
            item.label = 'changed'
        item.block()['resource']['text'] = 'changed'
        path.unlink()
        self.assertEqual(item.block(), {'type': 'resource', 'resource': {
            'uri': path.as_uri(), 'mimeType': 'text/markdown', 'text': source}})

    def test_pdf_and_video_are_blobs_not_inline_audio_or_text(self):
        for name, data, mime in [('diagram.PDF', PDF, 'application/pdf'), ('clip.mp4', MP4, 'video/mp4'),
                                 ('clip.webm', b'\x1aE\xdf\xa3webm', 'video/webm')]:
            with self.subTest(name=name):
                path = self.write(name, data)
                item = self.read(str(path), audio=False)
                self.assertEqual(item.size, len(data))
                self.assertEqual(item.block(), {'type': 'resource', 'resource': {
                    'uri': path.as_uri(), 'mimeType': mime, 'blob': b64encode(data).decode('ascii')}})

    def test_audio_uses_inline_data_and_needs_no_embedded_support(self):
        for name, data, mime in [('speech.wav', WAVE, 'audio/wav'), ('speech.mp3', b'ID3\x04\0\0', 'audio/mpeg'),
                                 ('speech.flac', b'fLaC\xff', 'audio/flac'), ('speech.ogg', b'OggS\x00', 'audio/ogg')]:
            with self.subTest(name=name):
                self.write(name, data)
                item = self.read(name, embedded=False)
                self.assertEqual(item.size, len(data))
                self.assertEqual(item.block(), {'type': 'audio', 'mimeType': mime,
                                                'data': b64encode(data).decode('ascii')})

    def test_capabilities_are_independent_and_required_before_reading(self):
        self.write('note.txt')
        self.write('report.pdf', PDF)
        self.write('clip.mp4', MP4)
        self.write('speech.wav', WAVE)
        with patch('os.read', wraps=os.read) as read:
            for name in ('note.txt', 'report.pdf', 'clip.mp4'):
                with self.assertRaisesRegex(ValueError, 'embedded'):
                    self.read(name, embedded=False)
            with self.assertRaisesRegex(ValueError, 'audio'):
                self.read('speech.wav', audio=False)
            with self.assertRaises(ValueError):
                self.read('speech.wav', audio=1)
            with self.assertRaises(ValueError):
                self.read('note.txt', embedded='true')
            read.assert_not_called()

    def test_confusing_extensions_invalid_text_and_wrong_media_headers_are_refused(self):
        cases = [('image.png', b'\x89PNG\r\n\x1a\n'), ('archive.zip', b'PK'), ('notes.bin', b'text'),
                 ('empty.md', b''), ('bad.txt', b'\xff'), ('binary.py', b'\0xyz'), ('exe.txt', b'a\x01b'),
                 ('doc.pdf', b'not a pdf'), ('speech.wav', b'RIFF....WEBP'), ('song.mp3', PDF),
                 ('clip.mp4', b'junk'), ('clip.webm', MP4), ('cover.mp4', b'\0\0\0\0ftypavif')]
        for name, data in cases:
            self.write(name, data)
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.read(name)

    def test_denies_hidden_and_credential_files_and_obvious_credentials_in_text(self):
        for name in ('.ssh/project.md', '.git/config.json', '.env.local.txt', 'secret.json', 'id_rsa.txt',
                     'credentials.json', 'secrets/plan.md', 'keys.pem.txt', 'service-account.json', 'access_token.txt'):
            self.write(name)
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.read(name)
        for data in (b'-----BEGIN OPENSSH PRIVATE KEY-----\nexample', b'{"client_secret": "example"}',
                     b'API_KEY=example', b'Authorization: Bearer example'):
            self.write('ordinary.txt', data)
            with self.assertRaisesRegex(ValueError, 'credential') as caught:
                self.read('ordinary.txt')
            self.assertNotIn('example', str(caught.exception))

    def test_credential_markers_cannot_be_hidden_behind_an_accepted_media_header(self):
        for name, header in (('report.pdf', PDF), ('clip.mp4', MP4), ('voice.wav', WAVE)):
            self.write(name, header + b'-----BEGIN RSA PRIVATE KEY-----\nexample')
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'credential'):
                self.read(name)
        self.write('settings.ini', b'aws_secret_access_key = example')
        with self.assertRaisesRegex(ValueError, 'credential'):
            self.read('settings.ini')

    def test_paths_are_local_inside_an_explicit_root_and_never_normalize_traversal(self):
        self.write('doc.txt')
        (self.cwd / 'docs').mkdir()
        outside = self.write(self.other / 'other.txt')
        for name in ('', None, b'doc.txt', 'doc.txt\x00', 'docs/../doc.txt', str(self.cwd / 'docs/../doc.txt'),
                     '../extra/other.txt', str(outside), outside.as_uri(), '//host/share/doc.txt', 'missing.txt'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.read(name)
        for roots in ((), (Path('.'),), (str(self.cwd),), None):
            with self.subTest(roots=roots), self.assertRaises(ValueError):
                media.read_attachment(roots, 'doc.txt', embedded=True, audio=True)
        self.roots = (self.cwd, media.validate_root(self.cwd, str(self.other)))
        self.assertEqual(self.read('other.txt').block()['resource']['uri'], outside.as_uri())
        self.write('other.txt')
        with self.assertRaisesRegex(ValueError, '[Aa]mbiguous'):
            self.read('other.txt')
        self.assertEqual(self.read(str(outside)).block()['resource']['uri'], outside.as_uri())

    @unittest.skipIf(os.name == 'nt', 'Uses temporary POSIX links and a FIFO')
    def test_file_directory_and_root_links_fifos_and_hardlinks_are_refused(self):
        real = self.write('real/doc.txt')
        (self.cwd / 'symlink.txt').symlink_to(real)
        (self.cwd / 'alias').symlink_to(real.parent, target_is_directory=True)
        os.mkfifo(self.cwd / 'pipe.txt')
        (self.cwd / 'directory.txt').mkdir()
        (self.cwd / 'hardlink.txt').hardlink_to(self.write(self.other / 'external.txt'))
        for name in ('symlink.txt', 'alias/doc.txt', 'pipe.txt', 'directory.txt', 'hardlink.txt'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.read(name)
        self.roots = (self.cwd / 'alias',)
        with self.assertRaises(ValueError):
            self.read('doc.txt')

    def test_four_mib_limit_precedes_encoding_and_oversize_body_is_not_read(self):
        limit = 4 * 1024 * 1024
        path = self.write('large.pdf', PDF.ljust(limit, b' '))
        self.assertEqual(self.read('large.pdf').size, limit)
        with path.open('ab') as file:
            file.write(b'!')
        with patch('os.read', wraps=os.read) as read:
            with self.assertRaisesRegex(ValueError, '4 MiB'):
                self.read('large.pdf')
            read.assert_not_called()

    def test_twenty_mib_audio_picker_and_read_limits_do_not_widen_embedded_resources(self):
        limit = 20 * 1024 * 1024
        sound = self.write('sample.wav', WAVE)
        with sound.open('ab') as file:
            file.truncate(limit)
        for name in ('large.txt', 'large.mp4', 'large.pdf'):
            with self.write(name).open('ab') as file:
                file.truncate(4 * 1024 * 1024 + 1)
        with patch('os.read', wraps=os.read) as read:
            self.assertEqual(media.candidates(self.roots, ''), [('sample.wav', str(sound))])
            read.assert_not_called()
        item = self.read('sample.wav', embedded=False)
        self.assertEqual(item.size, limit)
        self.assertTrue(item.data.startswith(WAVE))
        with sound.open('ab') as file:
            file.write(b'!')
        with patch('os.read', wraps=os.read) as read:
            self.assertEqual(media.candidates(self.roots, ''), [])
            with self.assertRaisesRegex(ValueError, '20 MiB'):
                self.read('sample.wav')
            for name in ('large.txt', 'large.mp4', 'large.pdf'):
                with self.assertRaisesRegex(ValueError, '4 MiB'):
                    self.read(name)
            read.assert_not_called()

    def test_windows_snapshot_compares_native_handles_not_incompatible_crt_stats(self):
        def open_binary(path):
            return os.open(os.fsdecode(path), os.O_RDONLY | getattr(os, 'O_BINARY', 0))

        for name, data in (('sample.wav', WAVE), ('sample.mp3', b'ID3\x04\0\0'), ('doc.txt', b'hello')):
            path = self.write(name, data)
            info = path.lstat()
            # A path stat and CRT fstat can disagree even on an unchanged Windows file.
            crt = SimpleNamespace(st_dev=info.st_dev + 1, st_ino=info.st_ino, st_size=len(data), st_nlink=1,
                                  st_mode=info.st_mode, st_mtime_ns=info.st_mtime_ns, st_ctime_ns=info.st_ctime_ns + 1)
            native = windows.Metadata(info.st_dev, info.st_ino, len(data), info.st_mtime_ns, info.st_ctime_ns,
                                      info.st_ctime_ns, 0, 1)
            with self.subTest(name=name), patch.object(media, '_directory', return_value=nullcontext(None)), \
                    patch('os.fstat', return_value=crt), patch.object(windows, 'stat', return_value=native) as entry, \
                    patch.object(windows, 'open', side_effect=open_binary), \
                    patch.object(windows, 'fstat', return_value=native) as handle:
                self.assertEqual(self.read(name).data, data)
                self.assertGreaterEqual(entry.call_count, 2)
                self.assertGreaterEqual(handle.call_count, 2)
                for change in (dict(st_ino=native.st_ino + 1), dict(st_ctime_ns=native.st_ctime_ns + 1),
                               dict(links=2), dict(attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)):
                    handle.return_value = replace(native, **change)
                    with patch('os.read', wraps=os.read) as read, self.assertRaises(ValueError):
                        self.read(name)
                    read.assert_not_called()
                handle.side_effect = [native, replace(native, creation_ns=native.creation_ns + 1)]
                with self.assertRaises(ValueError):
                    self.read(name)

    @unittest.skipIf(os.name == 'nt', 'POSIX directory-relative opens')
    def test_replacement_between_stat_and_open_is_not_read_and_fd_is_closed(self):
        original = self.write('doc.txt', b'original')
        replacement = self.write('swap.txt', b'new text')
        real_open, opened = os.open, []

        def replace_before_open(path, flags, **kwargs):
            if Path(path).name == original.name:
                replacement.replace(original)
                fd = real_open(path, flags, **kwargs)
                opened.append(fd)
                return fd
            return real_open(path, flags, **kwargs)

        with patch('os.open', side_effect=replace_before_open), patch('os.read', wraps=os.read) as read:
            with self.assertRaises(ValueError):
                self.read('doc.txt')
            self.assertEqual(len(opened), 1)
            read.assert_not_called()
            with self.assertRaises(OSError):
                os.fstat(opened[0])

    def test_picker_matches_relative_paths_and_a_choice_round_trips_across_roots(self):
        one = self.write('src/Example.py', b'first')
        two = self.write(self.other / 'src/Example.py', b'second')
        self.write('docs/Example.md')
        self.assertEqual(media.candidates(self.roots, '@SRC/ex'), [('src/Example.py', str(one))])
        self.roots = (self.cwd, self.other, self.cwd)
        rows = media.candidates(self.roots, 'src/ex')
        self.assertEqual({path for _, path in rows}, {str(one), str(two)})
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0][0], rows[1][0])
        self.assertEqual(media.candidates(self.roots, self.cwd.name), [])
        for label, path in rows:
            self.assertIn('src/Example.py', label)
            self.assertNotIn(str(self.base), label)
            item = self.read(path)
            self.assertEqual(item.label, label)
            self.assertEqual(item.block()['resource']['text'], 'first' if path == str(one) else 'second')

    def test_completion_uses_metadata_only_and_rechecks_at_selection(self):
        good = self.write('docs/Guide.md')
        sound = self.write('voice.wav', WAVE)
        for name in ('node_modules/lib/index.js', '.git/a.md', '.env', 'keys.pem', 'oauth_creds.json',
                     'credentials.json', 'config/secrets.yaml', 'private-key.txt', 'backup.zip', 'photo.png'):
            self.write(name)
        self.write('empty.md', b'')
        with self.write('big.pdf').open('ab') as file:
            file.truncate(4 * 1024 * 1024 + 1)
        with patch('os.read', wraps=os.read) as read:
            rows = media.candidates(self.roots, '')
            read.assert_not_called()
        self.assertEqual(rows, [('docs/Guide.md', str(good)), ('voice.wav', str(sound))])
        good.write_bytes(b'\0')
        with self.assertRaises(ValueError):
            self.read(rows[0][1])

    @unittest.skipIf(os.name == 'nt', 'Uses POSIX filenames, links and a FIFO')
    def test_picker_excludes_unsafe_labels_and_linked_or_nonregular_entries(self):
        good = self.write('docs/read me.txt')
        for name in ('bad\nname.md', 'hide\x1b[2J.md', 'dir\u202e/x.md', 'spoof\ue000.md'):
            self.write(name)
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.read(name)
        (self.cwd / 'link.txt').symlink_to(good)
        (self.cwd / 'alias').symlink_to(good.parent, target_is_directory=True)
        (self.cwd / 'other.txt').hardlink_to(self.write(self.other / 'external.txt'))
        os.mkfifo(self.cwd / 'pipe.txt')
        self.assertEqual(media.candidates(self.roots, ''), [('docs/read me.txt', str(good))])
        self.assertEqual(media.candidates((self.cwd / 'alias',), ''), [])

    def test_tab_caps_work_even_on_no_match_and_leaves_room_for_other_roots(self):
        self.write('skip.txt')
        goal = self.write(self.other / 'wanted.md')
        seen = []
        scan = os.scandir

        @contextmanager
        def wide_directory(directory):
            with scan(directory) as entries:
                entry = next(entries)

                def repeat():
                    for _ in range(5000 if entry.name == 'skip.txt' else 1):
                        seen.append(entry.name)
                        yield entry

                yield repeat()

        with patch('os.scandir', wide_directory):
            rows = media.candidates((self.cwd, self.other), 'wanted')
        self.assertEqual([path for _, path in rows], [str(goal)])
        self.assertIn('skip.txt', seen)
        self.assertLessEqual(len(seen), 4096)

    def test_picker_caps_results_and_rejects_invalid_queries(self):
        for i in range(110):
            self.write(f'row-{i:03}.txt')
        self.assertEqual(len(media.candidates(self.roots, '')), 100)
        self.assertEqual(media.candidates(self.roots, 'row-109'), [('row-109.txt', str(self.cwd / 'row-109.txt'))])
        for query in (None, '../extra', 'bad\x00query', 'x' * 4097):
            with self.subTest(query=repr(query)[:20]), self.assertRaises(ValueError):
                media.candidates(self.roots, query)
