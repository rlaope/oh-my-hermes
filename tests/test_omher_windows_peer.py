"""Run omher's Windows remote command locally; no sshd, credentials or live home."""
import base64
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SRC = Path(__file__).resolve().parents[1] / 'apps/omher/src-tauri/src'
BRIDGE = b'''import os, sys
assert os.environ.pop('OMHER_BRIDGE_TOKEN') == 'a' * 32
assert sys.argv[1:] == ['--port', '54321', '--app', '--exit-on-stdin-eof']
print('started', flush=True)
assert not os.read(0, 1)
''' + b'#' + b'x' * 1300000


@unittest.skipUnless(os.name == 'nt', 'requires native CMD and Windows PowerShell')
class WindowsPeer(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='omher 테스트 & ')
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.agent = self.home / 'local/hermes/hermes-agent/.hermes/bin'
        self.agent.mkdir(parents=True)
        self.env = dict(os.environ, USERPROFILE=temp.name, LOCALAPPDATA=str(self.home / 'local'),
                        PATH=os.path.expandvars(r'%SystemRoot%\System32;%SystemRoot%\System32\WindowsPowerShell\v1.0'))
        for key in ('HERMES_HOME', 'OMHER_HERMES_PYTHON', 'OMHER_BRIDGE_TOKEN'):
            self.env.pop(key, None)
        self.shim = self.agent / 'hermes.cmd'
        self.shim.write_bytes(f'\ufeff@echo off\r\n"{sys.executable}" -I -c never-run\r\n'.encode())

    def launch(self, shell, body, warm=False, token=b'a' * 32, loader_frame=None):
        ps = SRC / 'peer_windows.ps1'
        self.assertTrue(ps.is_file(), 'missing native entry point: sh -c cannot run on a stock Windows PATH')
        loader = (SRC / 'peer_windows.py').read_bytes()
        text = ps.read_text(encoding='utf-8').replace('BOOT_SIZE', str(len(loader))).replace(
            'BOOT_HASH', hashlib.sha256(loader).hexdigest()).replace('BRIDGE_SIZE', str(len(BRIDGE))).replace(
            'BRIDGE_HASH', hashlib.sha256(BRIDGE).hexdigest()).replace('BRIDGE_PORT', '54321')
        cmd = 'powershell.exe -NoLogo -NoProfile -NonInteractive -EncodedCommand ' + base64.b64encode(text.encode('utf-16le')).decode()
        self.assertLess(len(cmd), 7500)
        outer = ['cmd.exe', '/d', '/c'] if shell == 'cmd' else ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command']
        # No dependence on cmd.exe's automatic quoting of argv arrays on Windows.
        args = ' '.join([*outer, cmd])
        with subprocess.Popen(args, env=self.env, cwd=self.home, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as child:
            try:
                out, err = child.communicate(
                    (loader if loader_frame is None else loader_frame) + token + (b'' if warm else body), timeout=30)
            except subprocess.TimeoutExpired:
                child.kill()
                child.communicate()
                raise
            return child.returncode, out.decode('utf-8').splitlines(), err[:250]

    def test_copy_reuse_and_repair_without_sh_or_global_python(self):
        for shell in ('cmd', 'powershell'):
            with self.subTest(shell=shell):
                for warm in (False, True):
                    code, lines, err = self.launch(shell, BRIDGE, warm)
                    self.assertEqual(code, 0, err)
                    self.assertIn('OMHER_PEER_HAVE' if warm else 'OMHER_PEER_NEED', lines)
                    self.assertEqual(lines[-1], 'started')
                path, = (self.home / '.omher/peer').glob('*.py')
                self.assertEqual(path.read_bytes(), BRIDGE)
                path.write_bytes(b'broken')

    def test_unverified_loader_stops_before_receiving_a_token_or_bridge(self):
        loader = (SRC / 'peer_windows.py').read_bytes()
        for shell in ('cmd', 'powershell'):
            for frame in (loader[:-1], b'!' + loader[1:]):
                with self.subTest(shell=shell, length=len(frame)):
                    code, lines, _ = self.launch(shell, b'', token=b'', loader_frame=frame)
                    self.assertNotEqual(code, 0)
                    self.assertEqual(lines, ['OMHER_PEER_BOOT', 'OMHER_PEER_BAD_COPY'])
                    self.assertFalse((self.home / '.omher').exists())

    def test_rejects_a_short_or_corrupt_copy_and_short_token(self):
        for body, token in ((BRIDGE[:-1], b'a' * 32), (b'!' + BRIDGE[1:], b'a' * 32), (b'', b'a' * 31)):
            code, lines, _ = self.launch('cmd', body, token=token)
            self.assertNotEqual(code, 0)
            self.assertIn('OMHER_PEER_BAD_COPY', lines)
            self.assertNotIn('started', lines)
            self.assertFalse(list((self.home / '.omher/peer').glob('*')))

    def test_malformed_launchers_do_not_select_an_interpreter(self):
        self.shim.write_text(f'"{sys.executable}" -I -c unrelated\n', encoding='utf-8')
        (self.agent / 'hermes.exe').write_bytes(f'MZ\0#!{sys.executable} -I not-a-launcher'.encode())
        code, lines, _ = self.launch('cmd', BRIDGE)
        self.assertNotEqual(code, 0)
        self.assertTrue(any(x.startswith('OMHER_PEER_NO_HERMES') for x in lines), lines)

    def test_explicit_venv_precedes_a_different_homes_launcher(self):
        import venv

        custom = self.home / 'custom'
        env = custom / 'hermes-agent/venv'
        venv.EnvBuilder(with_pip=False).create(env)
        expected = env / 'Scripts/python.exe'
        self.env['HERMES_HOME'] = str(custom)
        for shell in ('cmd', 'powershell'):
            with self.subTest(shell=shell):
                code, lines, err = self.launch(shell, BRIDGE, warm=shell == 'powershell')
                self.assertEqual(code, 0, err)
                python, = (s.removeprefix('OMHER_PEER_PYTHON ') for s in lines if s.startswith('OMHER_PEER_PYTHON '))
                self.assertEqual(Path(python), expected)
                self.assertEqual(lines[-1], 'started')

    def test_discovery_preserves_internal_spaces_and_trims_outer_whitespace(self):
        import venv

        root = self.home / '지정  & home'
        env = root / 'hermes-agent/venv'
        venv.EnvBuilder(with_pip=False).create(env)
        expected = env / 'Scripts/python.exe'
        launcher = self.home / 'shim/bin/hermes.cmd'
        launcher.parent.mkdir(parents=True)
        launcher.write_text(f"@echo off\n'{expected}' -I -c never-run\n", encoding='utf-8')
        for shell in ('cmd', 'powershell'):
            for key, value in [('HERMES_HOME', str(launcher.parent.parent)),
                               ('HERMES_HOME', f' {root} '),
                               ('HERMES_HOME', str(root / 'profiles/name') + '\\\\'),
                               ('OMHER_HERMES_PYTHON', f' {expected} ')]:
                with self.subTest(shell=shell, key=key, value=value):
                    self.env.pop('HERMES_HOME', None)
                    self.env.pop('OMHER_HERMES_PYTHON', None)
                    self.env[key] = value
                    code, lines, err = self.launch(shell, BRIDGE, warm=(self.home / '.omher/peer').exists())
                    self.assertEqual(code, 0, (lines, err))
                    self.assertIn(f'OMHER_PEER_PYTHON {expected}', lines)
                    self.assertEqual(lines[-1], 'started')

    def test_profile_does_not_require_root_config_or_hide_the_default_install(self):
        root = self.home / 'local/hermes'
        self.env['HERMES_HOME'] = str(root / 'profiles/second')
        self.env['LOCALAPPDATA'] = str(self.home / 'other')
        code, lines, err = self.launch('cmd', BRIDGE)
        self.assertEqual(code, 0, (lines, err))
        self.env['HERMES_HOME'] = str(self.home / 'custom')
        self.env['LOCALAPPDATA'] = str(root.parent)
        code, lines, err = self.launch('powershell', BRIDGE, warm=True)
        self.assertEqual(code, 0, (lines, err))
        self.assertIn('OMHER_PEER_HAVE', lines)

    def test_profile_finds_the_root_launcher_and_never_runs_the_shim(self):
        self.shim.unlink()
        root = self.home / 'local/hermes'
        (root / 'config.yaml').touch()
        self.env['HERMES_HOME'] = str(root / 'profiles/second')
        self.env['OMHER_HERMES_PYTHON'] = str(root / 'missing.exe')
        (self.agent / 'hermes.exe').write_bytes(f'MZ\0#!"{sys.executable}" -I\r\nPK\x03\x04'.encode())
        code, lines, err = self.launch('powershell', BRIDGE)
        self.assertEqual(code, 0, err)
        self.assertEqual(lines[-1], 'started')

    def test_cache_rejects_a_junction_at_either_directory(self):
        # mklink /J works without Developer Mode. Both targets are disposable.
        outside = self.home / 'redirected'
        outside.mkdir()
        for link in (self.home / '.omher', self.home / '.omher/peer'):
            with self.subTest(link=link.name):
                link.parent.mkdir(exist_ok=True)
                subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(link), str(outside)],
                               check=True, capture_output=True, cwd=self.home)
                try:
                    code, lines, _ = self.launch('cmd', BRIDGE)
                    self.assertEqual(list(outside.iterdir()), [])
                    self.assertNotEqual(code, 0)
                    self.assertIn('OMHER_PEER_BAD_COPY', lines)
                    self.assertNotIn('started', lines)
                finally:
                    link.rmdir()

    def test_concurrent_cold_starts_keep_the_first_valid_copy(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import ExitStack

        cache = self.home / '.omher/peer'
        digest = hashlib.sha256(BRIDGE).hexdigest()
        args = [sys.executable, '-I', '-B', '-u', str(SRC / 'peer_windows.py'), digest, str(len(BRIDGE)), '54321']
        with ExitStack() as stack, ThreadPoolExecutor(3) as pool:
            children = [stack.enter_context(subprocess.Popen(args, env=self.env, cwd=self.home,
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)) for _ in range(3)]
            try:
                for child in children:
                    child.stdin.write(b'a' * 32)
                    child.stdin.flush()
                    for marker in (b'OMHER_PEER_PYTHON', b'OMHER_PEER_PYVER', b'OMHER_PEER_NEED'):
                        self.assertTrue(pool.submit(child.stdout.readline).result(10).startswith(marker))
                # All clients saw NEED. A completed upload must not be replaced by a late writer.
                out, err = children[0].communicate(BRIDGE, timeout=10)
                self.assertEqual(children[0].returncode, 0, (out, err))
                target, = cache.iterdir()
                first = target.stat()
                pending = [pool.submit(child.communicate, BRIDGE, timeout=10) for child in children[1:]]
                for child, response in zip(children[1:], pending):
                    out, err = response.result(12)
                    self.assertEqual(child.returncode, 0, (out, err))
                    self.assertIn(b'started', out)
                self.assertEqual(list(cache.iterdir()), [target])
                self.assertTrue(os.path.samestat(first, target.stat()))
                self.assertEqual(target.read_bytes(), BRIDGE)
            finally:
                for child in children:
                    if child.poll() is None:
                        child.kill()

    def test_locked_concurrent_winner_must_match_the_entire_bridge(self):
        from concurrent.futures import ThreadPoolExecutor

        cache = self.home / '.omher/peer'
        digest = hashlib.sha256(BRIDGE).hexdigest()
        target = cache / f'omher_bridge-{digest[:12]}.py'
        args = [sys.executable, '-I', '-B', '-u', str(SRC / 'peer_windows.py'), digest, str(len(BRIDGE)), '54321']
        for winner in (BRIDGE, BRIDGE[:-1] + b'!', BRIDGE[:-1]):
            with self.subTest(valid=winner == BRIDGE, size=len(winner)), ThreadPoolExecutor(1) as pool, \
                    subprocess.Popen(args, env=self.env, cwd=self.home, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
                try:
                    child.stdin.write(b'a' * 32)
                    child.stdin.flush()
                    for marker in (b'OMHER_PEER_PYTHON', b'OMHER_PEER_PYVER', b'OMHER_PEER_NEED'):
                        self.assertTrue(pool.submit(child.stdout.readline).result(10).startswith(marker))
                    # A second process publishes after NEED and holds the file open without delete sharing.
                    target.write_bytes(winner)
                    with target.open('rb'):
                        out, err = child.communicate(BRIDGE, timeout=10)
                    self.assertEqual(child.returncode, 0 if winner == BRIDGE else 5, (out, err))
                    self.assertIn(b'started' if winner == BRIDGE else b'OMHER_PEER_BAD_COPY', out)
                    self.assertEqual(list(cache.iterdir()), [target])
                    self.assertEqual(target.read_bytes(), winner)
                finally:
                    if child.poll() is None:
                        child.kill()
                    target.unlink(missing_ok=True)

    def test_failed_replace_never_executes_or_leaves_a_partial_file(self):
        cache = self.home / '.omher/peer'
        target = cache / f'omher_bridge-{hashlib.sha256(BRIDGE).hexdigest()[:12]}.py'
        target.mkdir(parents=True)
        code, lines, _ = self.launch('cmd', BRIDGE)
        self.assertNotEqual(code, 0)
        self.assertIn('OMHER_PEER_BAD_COPY', lines)
        self.assertNotIn('started', lines)
        self.assertEqual(list(cache.iterdir()), [target])

    def test_missing_interpreter_is_explicit(self):
        self.shim.unlink()
        code, lines, _ = self.launch('powershell', b'')
        self.assertNotEqual(code, 0)
        self.assertTrue(any(x.startswith('OMHER_PEER_NO_HERMES') for x in lines), lines)
